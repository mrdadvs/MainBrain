"""Command-line importer: python -m resolve_import <project_id> [options].

Exit codes: 0 success, 1 cancelled, 2 setup or API error, 3 not enough free space,
4 copy failed, 5 Resolve step failed.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .config import DEFAULT_NAS_SERVER_PREFIX, DEFAULT_NAS_WINDOWS_ROOT, get_or_prompt, load_config
from .manifest import is_downloaded, load_manifest, orphan_clip_ids, pending_clips, save_manifest
from .plan import Preflight, build_plan, build_preflight, fetch_import_plan, project_folder_name
from .resolve_build import ResolveImportError, connect_resolve, import_plan_into_resolve
from .transfer import TransferError, copy_verified, free_space_bytes

EXIT_OK, EXIT_CANCELLED, EXIT_SETUP, EXIT_SPACE, EXIT_COPY, EXIT_RESOLVE = 0, 1, 2, 3, 4, 5


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m resolve_import",
        description="Copy a VRBE project's original media from the NAS and build its DaVinci Resolve bins and clip selections.",
    )
    parser.add_argument("project_id", type=int)
    parser.add_argument("--api-url", help="VRBE API base URL for this run only (default: remembered setting)")
    parser.add_argument("--dest", help="Local root folder for this run only (default: remembered setting)")
    parser.add_argument("--preflight-only", action="store_true", help="Show the report and stop")
    parser.add_argument("--copy-only", action="store_true", help="Copy media but do not touch Resolve")
    parser.add_argument("--yes", action="store_true", help="Do not ask for confirmation")
    return parser.parse_args(argv)


def human_size(num_bytes: int) -> str:
    size = float(num_bytes)
    for unit in ("B", "KiB", "MiB", "GiB"):
        if size < 1024:
            return f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} TiB"


def print_preflight(preflight: Preflight, pending_count: int, clip_count: int) -> None:
    rows = [
        ("Destination", preflight.destination),
        ("Scenes", str(preflight.scene_count)),
        ("Clip selections", str(preflight.clip_count)),
        ("Unique source files", str(preflight.unique_source_count)),
        ("Total original media", human_size(preflight.total_bytes)),
        ("Already downloaded", human_size(preflight.already_local_bytes)),
        ("Required transfer", human_size(preflight.transfer_bytes)),
        ("Free space at destination", human_size(preflight.free_bytes)),
        ("Clips to add in Resolve", f"{pending_count} of {clip_count}"),
    ]
    width = max(len(label) for label, _ in rows)
    for label, value in rows:
        print(f"{label:<{width}}  {value}")
    for warning in preflight.warnings:
        print(f"WARNING: {warning}")


def _copy_one(source, media_dir: Path, label: str, copied_before: int, total_bytes: int) -> None:
    def progress(copied: int) -> None:
        overall = (copied_before + copied) / total_bytes if total_bytes else 1.0
        print(f"\r{label} {source.filename}: {human_size(copied)} of {human_size(source.size_bytes)}  overall {overall:.0%}",
              end="", flush=True)

    copy_verified(
        Path(source.nas_windows_path),
        media_dir / source.local_name,
        size_bytes=source.size_bytes,
        sha256=source.sha256,
        progress=progress,
    )
    print(f"\r{label} {source.filename}: copied and verified" + " " * 40)


def _copy_missing(missing: list, media_dir: Path, project_dir: Path, manifest: dict, total_bytes: int) -> None:
    copied_before = 0
    for index, source in enumerate(missing, start=1):
        _copy_one(source, media_dir, f"[{index}/{len(missing)}]", copied_before, total_bytes)
        manifest["sources"][source.local_name] = {
            "video_id": source.video_id,
            "sha256": source.sha256,
            "size_bytes": source.size_bytes,
            "nas_path": source.nas_windows_path,
        }
        save_manifest(project_dir, manifest)
        copied_before += source.size_bytes


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    config = load_config()
    try:
        api_url = args.api_url or get_or_prompt(config, "api_url", "VRBE API base URL (e.g. http://192.168.1.10:8502): ")
        local_root = Path(args.dest or get_or_prompt(config, "local_root", r"Local folder for project media (e.g. C:\VRBE): "))
    except ValueError as exc:
        print(f"Setup error: {exc}")
        return EXIT_SETUP

    try:
        raw = fetch_import_plan(api_url, args.project_id)
        plan = build_plan(
            raw,
            server_prefix=config.get("nas_server_prefix", DEFAULT_NAS_SERVER_PREFIX),
            windows_root=config.get("nas_windows_root", DEFAULT_NAS_WINDOWS_ROOT),
        )
    except (OSError, ValueError, KeyError) as exc:
        print(f"Could not build the import plan: {exc}")
        return EXIT_SETUP

    project_dir = local_root / project_folder_name(plan)
    media_dir = project_dir / "media"
    manifest = load_manifest(project_dir, plan.project_id)
    already = {src.local_name for src in plan.sources.values() if is_downloaded(media_dir, src, manifest)}
    try:
        preflight = build_preflight(plan, media_dir, already, free_space_bytes(media_dir))
    except OSError as exc:
        print(f"Local destination is not available: {exc}")
        return EXIT_SETUP

    pending = pending_clips(plan, manifest)
    print_preflight(preflight, len(pending), plan.clip_count)
    for clip_id in orphan_clip_ids(plan, manifest):
        print(f"NOTE: clip {clip_id} was imported earlier but is no longer in VRBE; it is left untouched in Resolve")
    if args.preflight_only:
        return EXIT_OK

    if preflight.transfer_bytes > preflight.free_bytes:
        print("Not enough free space for the required transfer. Nothing was copied.")
        return EXIT_SPACE
    if not args.yes and input("Proceed? [y/N] ").strip().lower() not in ("y", "yes"):
        print("Cancelled.")
        return EXIT_CANCELLED

    missing = [src for src in plan.sources.values() if src.local_name not in already]
    try:
        _copy_missing(missing, media_dir, project_dir, manifest, preflight.transfer_bytes)
    except (OSError, TransferError) as exc:
        print(f"\nCopy failed: {exc}\nFiles already verified are recorded; rerun to resume.")
        return EXIT_COPY

    if args.copy_only:
        print("Copy finished. Resolve step skipped (--copy-only).")
        return EXIT_OK

    try:
        resolve = connect_resolve()
        result = import_plan_into_resolve(resolve, plan, media_dir, manifest, lambda: save_manifest(project_dir, manifest))
    except ResolveImportError as exc:
        print(f"Resolve step failed: {exc}\nCopied media is kept. Fix the problem and rerun to resume.")
        return EXIT_RESOLVE

    print(f"Resolve project: {result.project_name}")
    print(f"Bins created: {result.bins_created}; clip selections added: {result.clips_added}")
    for warning in result.warnings:
        print(f"WARNING: {warning}")
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
