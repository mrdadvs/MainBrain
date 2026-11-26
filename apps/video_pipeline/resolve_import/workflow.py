"""Importer steps shared by the command line and the Tkinter window.

Nothing here prints or shows dialogs. Callers receive Progress events and an ImportOutcome.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .config import DEFAULT_NAS_SERVER_PREFIX, DEFAULT_NAS_WINDOWS_ROOT
from .manifest import is_downloaded, load_manifest, orphan_clip_ids, pending_clips, save_manifest
from .plan import (
    ClipItem,
    ImportPlan,
    Preflight,
    SceneBin,
    SourceFile,
    build_plan,
    build_preflight,
    fetch_import_plan,
    project_folder_name,
    resolve_project_name,
)
from .resolve_build import BuildResult, ResolveImportError, connect_resolve, import_plan_into_resolve
from .transfer import TransferError, copy_verified, free_space_bytes


class PrepareError(RuntimeError):
    """The plan could not be fetched or the destination is unusable. The message is shown to the user."""


class Status(enum.Enum):
    OK = "ok"
    CANCELLED = "cancelled"
    NO_SPACE = "no_space"
    COPY_FAILED = "copy_failed"
    RESOLVE_FAILED = "resolve_failed"


@dataclass(frozen=True)
class Progress:
    """One progress event. `phase` is "copying", "verifying", "copied" (file finished) or "importing"."""

    phase: str
    filename: str
    file_index: int  # 1-based; 0 during the Resolve step
    file_total: int
    file_copied: int
    file_size: int
    bytes_done: int  # overall, including the bytes of the file in progress
    bytes_total: int


@dataclass(frozen=True)
class ImportOutcome:
    status: Status
    message: str = ""
    result: BuildResult | None = None


@dataclass
class Prepared:
    plan: ImportPlan
    project_dir: Path
    media_dir: Path
    manifest: dict
    preflight: Preflight
    pending: list[tuple[SceneBin, ClipItem]]
    orphan_ids: list[str]
    missing: list[SourceFile]

    @property
    def resolve_project_recorded(self) -> bool:
        return bool(self.manifest.get("resolve_project"))

    @property
    def resolve_project_name(self) -> str:
        return self.manifest.get("resolve_project") or resolve_project_name(self.plan)


def prepare(
    api_url: str,
    project_id: int,
    local_root: Path,
    *,
    nas_server_prefix: str = DEFAULT_NAS_SERVER_PREFIX,
    nas_windows_root: str = DEFAULT_NAS_WINDOWS_ROOT,
) -> Prepared:
    try:
        raw = fetch_import_plan(api_url, project_id)
    except (OSError, ValueError, KeyError) as exc:
        raise PrepareError(f"Could not build the import plan: {exc}") from exc
    return prepare_from_payload(raw, local_root, nas_server_prefix=nas_server_prefix, nas_windows_root=nas_windows_root)


def prepare_from_payload(
    raw: dict,
    local_root: Path,
    *,
    nas_server_prefix: str = DEFAULT_NAS_SERVER_PREFIX,
    nas_windows_root: str = DEFAULT_NAS_WINDOWS_ROOT,
) -> Prepared:
    """Build the plan, read the manifest and compute the preflight. Writes nothing."""
    try:
        plan = build_plan(raw, server_prefix=nas_server_prefix, windows_root=nas_windows_root)
    except (OSError, ValueError, KeyError) as exc:
        raise PrepareError(f"Could not build the import plan: {exc}") from exc

    project_dir = Path(local_root) / project_folder_name(plan)
    media_dir = project_dir / "media"
    manifest = load_manifest(project_dir, plan.project_id)
    already = {src.local_name for src in plan.sources.values() if is_downloaded(media_dir, src, manifest)}
    try:
        preflight = build_preflight(plan, media_dir, already, free_space_bytes(media_dir))
    except OSError as exc:
        raise PrepareError(f"Local destination is not available: {exc}") from exc

    return Prepared(
        plan=plan,
        project_dir=project_dir,
        media_dir=media_dir,
        manifest=manifest,
        preflight=preflight,
        pending=pending_clips(plan, manifest),
        orphan_ids=orphan_clip_ids(plan, manifest),
        missing=[src for src in plan.sources.values() if src.local_name not in already],
    )


def preview_still_valid(shown: Prepared, fresh: Prepared) -> bool:
    """True if the copy and Resolve work is still what the user reviewed in the preview."""
    return (
        shown.preflight.transfer_bytes == fresh.preflight.transfer_bytes
        and sorted(src.local_name for src in shown.missing) == sorted(src.local_name for src in fresh.missing)
        and [clip.clip_id for _, clip in shown.pending] == [clip.clip_id for _, clip in fresh.pending]
    )


def human_size(num_bytes: int) -> str:
    size = float(num_bytes)
    for unit in ("B", "KiB", "MiB", "GiB"):
        if size < 1024:
            return f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} TiB"


def copy_missing(
    prepared: Prepared,
    progress: Callable[[Progress], None] | None = None,
    cancelled: Callable[[], bool] = lambda: False,
) -> bool:
    """Copy each missing original and record it in the manifest once verified.

    Returns False if `cancelled` was true before a file started. A file in progress always finishes.
    """
    total_bytes = prepared.preflight.transfer_bytes
    files_total = len(prepared.missing)
    copied_before = 0
    for index, source in enumerate(prepared.missing, start=1):
        if cancelled():
            return False
        _copy_one(prepared, source, index, files_total, copied_before, total_bytes, progress)
        prepared.manifest["sources"][source.local_name] = {
            "video_id": source.video_id,
            "sha256": source.sha256,
            "size_bytes": source.size_bytes,
            "nas_path": source.nas_windows_path,
        }
        save_manifest(prepared.project_dir, prepared.manifest)
        copied_before += source.size_bytes
        _emit(progress, "copied", source, index, files_total, source.size_bytes, copied_before, total_bytes)
    return True


def _copy_one(prepared, source, index, files_total, copied_before, total_bytes, progress) -> None:
    def on_bytes(copied: int) -> None:
        _emit(progress, "copying", source, index, files_total, copied, copied_before + copied, total_bytes)

    def on_verify() -> None:
        _emit(progress, "verifying", source, index, files_total, source.size_bytes, copied_before + source.size_bytes, total_bytes)

    copy_verified(
        Path(source.nas_windows_path),
        prepared.media_dir / source.local_name,
        size_bytes=source.size_bytes,
        sha256=source.sha256,
        progress=on_bytes,
        on_verify=on_verify,
    )


def _emit(progress, phase, source, index, files_total, copied, bytes_done, bytes_total) -> None:
    if progress:
        progress(Progress(phase, source.filename, index, files_total, copied, source.size_bytes, bytes_done, bytes_total))


def run_import(
    prepared: Prepared,
    *,
    progress: Callable[[Progress], None] | None = None,
    cancelled: Callable[[], bool] = lambda: False,
    confirm: Callable[[], bool] = lambda: True,
    copy_only: bool = False,
) -> ImportOutcome:
    """Check space, confirm, copy missing media, then add bins and clip selections to Resolve.

    Each step stops with a clear status instead of raising. Copied media and the manifest are kept on failure.
    """
    preflight = prepared.preflight
    if preflight.transfer_bytes > preflight.free_bytes:
        return ImportOutcome(Status.NO_SPACE, "Not enough free space for the required transfer. Nothing was copied.")
    if not confirm():
        return ImportOutcome(Status.CANCELLED, "Cancelled.")

    try:
        finished = copy_missing(prepared, progress, cancelled)
    except (OSError, TransferError) as exc:
        return ImportOutcome(
            Status.COPY_FAILED,
            f"Copy failed: {exc}\nFiles already verified are recorded; rerun to resume.",
        )
    if not finished or cancelled():
        return ImportOutcome(
            Status.CANCELLED,
            "Cancelled between files. Verified files are kept in the manifest. Resolve was not changed; rerun to resume.",
        )
    if copy_only:
        return ImportOutcome(Status.OK, "Copy finished. Resolve step skipped (--copy-only).")

    def on_clip(name: str) -> None:
        if progress:
            progress(Progress("importing", name, 0, 0, 0, 0, preflight.transfer_bytes, preflight.transfer_bytes))

    try:
        resolve = connect_resolve()
        result = import_plan_into_resolve(
            resolve,
            prepared.plan,
            prepared.media_dir,
            prepared.manifest,
            lambda: save_manifest(prepared.project_dir, prepared.manifest),
            on_clip,
        )
    except ResolveImportError as exc:
        return ImportOutcome(
            Status.RESOLVE_FAILED,
            f"Resolve step failed: {exc}\nCopied media is kept. Fix the problem and rerun to resume.",
        )
    return ImportOutcome(Status.OK, result=result)
