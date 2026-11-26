"""Adds VRBE bins and clip selections to a DaVinci Resolve project via its scripting API.

Only adds Media Pool items. It never deletes items or folders and never touches timelines.
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from .manifest import pending_clips
from .plan import ClipItem, ImportPlan, SceneBin, project_tag, resolve_project_name

DEFAULT_SCRIPTING_DIR = (
    Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData"))
    / "Blackmagic Design" / "DaVinci Resolve" / "Support" / "Developer" / "Scripting"
)


class ResolveImportError(RuntimeError):
    pass


@dataclass
class BuildResult:
    project_name: str
    bins_created: int = 0
    clips_added: int = 0
    warnings: list[str] = field(default_factory=list)


def connect_resolve(scripting_dir: Path | None = None):
    """Return the running Resolve instance. Resolve must be open with external scripting enabled."""
    base = scripting_dir or Path(os.environ.get("RESOLVE_SCRIPT_API", DEFAULT_SCRIPTING_DIR))
    modules = base / "Modules"
    if not (modules / "DaVinciResolveScript.py").is_file():
        raise ResolveImportError(f"DaVinciResolveScript.py not found in {modules}; set RESOLVE_SCRIPT_API")
    if str(modules) not in sys.path:
        sys.path.append(str(modules))
    try:
        import DaVinciResolveScript
    except ImportError as exc:
        raise ResolveImportError(f"Could not load the Resolve scripting module: {exc}") from exc
    try:
        resolve = DaVinciResolveScript.scriptapp("Resolve")
    except Exception as exc:
        raise ResolveImportError(f"Resolve scripting connection failed: {exc}") from exc
    if resolve is None:
        raise ResolveImportError(
            "Resolve is not running, or external scripting is disabled "
            "(Preferences > System > General > External scripting)"
        )
    return resolve


def _open_project(resolve, project_id: int, default_name: str):
    """Open the Resolve project tagged with this VRBE project ID, or create it.

    Matching is by the "[VRBE <id>]" tag, so a project renamed in Resolve is reused rather than duplicated.
    """
    manager = resolve.GetProjectManager()
    tag = project_tag(project_id)
    matches = [name for name in manager.GetProjectListInCurrentFolder() or [] if tag in name]
    if len(matches) > 1:
        raise ResolveImportError(
            f"More than one Resolve project is tagged {tag}: {', '.join(matches)}. "
            "Rename or delete the extra copies in Resolve, then run the import again."
        )
    name = matches[0] if matches else default_name
    project = manager.LoadProject(name) if matches else manager.CreateProject(name)
    if not project:
        raise ResolveImportError(f"Could not open or create Resolve project '{name}'")
    return name, project


def _find_bin(root, name: str):
    for folder in root.GetSubFolderList() or []:
        if folder.GetName() == name:
            return folder
    return None


def _folder_contains(folder, item) -> bool:
    target = item.GetUniqueId()
    return any(clip.GetUniqueId() == target for clip in folder.GetClipList() or [])


def _place_clip(media_pool, media_storage, clip: ClipItem, path: Path) -> list:
    """Add one clip selection to the current bin and return the new Media Pool items.

    Still images use MediaPool.ImportMedia. Video ranges use MediaStorage.AddItemListToMediaPool,
    the only call that accepts startFrame/endFrame.
    """
    if clip.start_frame is None:
        return media_pool.ImportMedia([str(path)])
    info = {"media": str(path), "startFrame": clip.start_frame, "endFrame": clip.end_frame}
    return media_storage.AddItemListToMediaPool([info])


def import_plan_into_resolve(
    resolve, plan: ImportPlan, media_dir: Path, manifest: dict, save, on_clip: Callable[[str], None] | None = None
) -> BuildResult:
    """Add missing bins and clip selections. Clips already in the manifest are skipped.

    `save` is called as soon as Resolve returns each new item, so an interrupted run resumes without duplicates.
    `on_clip` receives each clip name after it is added (for progress display).
    Any scripting exception is reported as ResolveImportError; copied media and the manifest are kept.
    """
    pending = pending_clips(plan, manifest)
    for _, clip in pending:
        path = media_dir / plan.sources[clip.video_id].local_name
        if not path.is_file():
            raise ResolveImportError(f"Local media is missing: {path}. Run the copy step first.")

    name, project = _open_project(resolve, plan.project_id, resolve_project_name(plan))
    manifest["resolve_project"] = name
    save()

    result = BuildResult(project_name=name)
    try:
        media_pool = project.GetMediaPool()
        media_storage = resolve.GetMediaStorage()
        if media_storage is None:
            raise ResolveImportError("Resolve returned no Media Storage object")
        root = media_pool.GetRootFolder()
        for scene in plan.scenes:
            folder = _find_bin(root, scene.bin_name)
            if folder is None:
                folder = media_pool.AddSubFolder(root, scene.bin_name)
                if not folder:
                    raise ResolveImportError(f"Could not create bin {scene.bin_name}")
                result.bins_created += 1
            media_pool.SetCurrentFolder(folder)
            for clip in scene.clips:
                if str(clip.clip_id) in manifest["clips"]:
                    continue
                path = media_dir / plan.sources[clip.video_id].local_name
                items = _place_clip(media_pool, media_storage, clip, path)
                if not items:
                    raise ResolveImportError(f"Resolve did not create a media pool item for {clip.name}")
                item = items[0]
                manifest["clips"][str(clip.clip_id)] = {
                    "bin": scene.bin_name,
                    "name": clip.name,
                    "resolve_item_id": item.GetUniqueId(),
                }
                save()
                result.clips_added += 1
                item.SetClipProperty("Clip Name", clip.name)
                # SetClipProperty's return value is not a reliable success signal, so verify by reading the name back.
                if item.GetClipProperty("Clip Name") != clip.name:
                    result.warnings.append(f"Could not rename {clip.name}; it keeps Resolve's default name")
                if clip.start_frame is None and not _folder_contains(folder, item):
                    result.warnings.append(f"{clip.name}: Resolve did not place the image in {scene.bin_name}; check it manually")
                if on_clip:
                    on_clip(clip.name)
    except ResolveImportError:
        raise
    except Exception as exc:
        raise ResolveImportError(f"Resolve scripting error: {exc}") from exc
    return result
