"""Importer entry point.

`python -m resolve_import` with no arguments opens the Tkinter window.
`python -m resolve_import <project_id> [options]` runs the command-line importer.

CLI exit codes: 0 success, 1 cancelled, 2 setup or API error, 3 not enough free space,
4 copy failed, 5 Resolve step failed.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .config import DEFAULT_NAS_SERVER_PREFIX, DEFAULT_NAS_WINDOWS_ROOT, get_or_prompt, load_config
from .plan import Preflight
from .workflow import PrepareError, Progress, Status, human_size, prepare, run_import

EXIT_OK, EXIT_CANCELLED, EXIT_SETUP, EXIT_SPACE, EXIT_COPY, EXIT_RESOLVE = 0, 1, 2, 3, 4, 5

EXIT_BY_STATUS = {
    Status.CANCELLED: EXIT_CANCELLED,
    Status.NO_SPACE: EXIT_SPACE,
    Status.COPY_FAILED: EXIT_COPY,
    Status.RESOLVE_FAILED: EXIT_RESOLVE,
}


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m resolve_import",
        description="Copy a VRBE project's original media from the NAS and build its DaVinci Resolve bins and clip selections. "
        "Run with no arguments to open the window instead.",
    )
    parser.add_argument("project_id", type=int)
    parser.add_argument("--api-url", help="VRBE API base URL for this run only (default: remembered setting)")
    parser.add_argument("--dest", help="Local root folder for this run only (default: remembered setting)")
    parser.add_argument("--preflight-only", action="store_true", help="Show the report and stop")
    parser.add_argument("--copy-only", action="store_true", help="Copy media but do not touch Resolve")
    parser.add_argument("--yes", action="store_true", help="Do not ask for confirmation")
    return parser.parse_args(argv)


def wants_gui(argv: list[str]) -> bool:
    return not argv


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


class _CopyPrinter:
    """Prints one progress line per file, overwriting it while bytes arrive."""

    def __call__(self, event: Progress) -> None:
        label = f"[{event.file_index}/{event.file_total}]"
        if event.phase == "copying":
            overall = event.bytes_done / event.bytes_total if event.bytes_total else 1.0
            print(
                f"\r{label} {event.filename}: {human_size(event.file_copied)} of {human_size(event.file_size)}"
                f"  overall {overall:.0%}",
                end="",
                flush=True,
            )
        elif event.phase == "copied":
            print(f"\r{label} {event.filename}: copied and verified" + " " * 40)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    config = load_config()
    try:
        api_url = args.api_url or get_or_prompt(config, "api_url", "VRBE API base URL (e.g. http://192.168.1.10:8502): ")
        local_root = Path(args.dest or get_or_prompt(config, "local_root", r"Local folder for project media (e.g. C:\VRBE): "))
    except ValueError as exc:
        print(f"Setup error: {exc}")
        return EXIT_SETUP

    try:
        prepared = prepare(
            api_url,
            args.project_id,
            local_root,
            nas_server_prefix=config.get("nas_server_prefix", DEFAULT_NAS_SERVER_PREFIX),
            nas_windows_root=config.get("nas_windows_root", DEFAULT_NAS_WINDOWS_ROOT),
        )
    except PrepareError as exc:
        print(str(exc))
        return EXIT_SETUP

    print_preflight(prepared.preflight, len(prepared.pending), prepared.plan.clip_count)
    for clip_id in prepared.orphan_ids:
        print(f"NOTE: clip {clip_id} was imported earlier but is no longer in VRBE; it is left untouched in Resolve")
    if args.preflight_only:
        return EXIT_OK

    def confirm() -> bool:
        return args.yes or input("Proceed? [y/N] ").strip().lower() in ("y", "yes")

    outcome = run_import(prepared, progress=_CopyPrinter(), confirm=confirm, copy_only=args.copy_only)
    if outcome.status is not Status.OK:
        message = outcome.message
        print(("\n" + message) if outcome.status is Status.COPY_FAILED else message)
        return EXIT_BY_STATUS[outcome.status]
    if outcome.result is None:
        print(outcome.message)
        return EXIT_OK

    print(f"Resolve project: {outcome.result.project_name}")
    print(f"Bins created: {outcome.result.bins_created}; clip selections added: {outcome.result.clips_added}")
    for warning in outcome.result.warnings:
        print(f"WARNING: {warning}")
    return EXIT_OK


def run(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if wants_gui(argv):
        from .gui import launch

        return launch()
    return main(argv)


if __name__ == "__main__":
    sys.exit(run())
