"""Turns the VRBE import-plan payload into copy and Resolve work items."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath, PureWindowsPath
from urllib.request import urlopen

VIDEO_EXTENSIONS = frozenset({".mp4", ".mov", ".mkv", ".avi", ".m4v"})
IMAGE_EXTENSIONS = frozenset({".jpg", ".jpeg", ".png"})
SUPPORTED_EXTENSIONS = {"video": VIDEO_EXTENSIONS, "image": IMAGE_EXTENSIONS}


@dataclass(frozen=True)
class SourceFile:
    video_id: int
    media_type: str
    filename: str
    size_bytes: int
    sha256: str
    fps: float | None
    nas_windows_path: str
    local_name: str


@dataclass(frozen=True)
class ClipItem:
    clip_id: int
    video_id: int
    name: str
    start_frame: int | None  # None for still images, which are imported whole
    end_frame: int | None


@dataclass(frozen=True)
class SceneBin:
    number: int
    bin_name: str
    clips: tuple[ClipItem, ...]


@dataclass
class ImportPlan:
    project_id: int
    project_title: str
    scenes: list[SceneBin]
    sources: dict[int, SourceFile]
    warnings: list[str] = field(default_factory=list)

    @property
    def clip_count(self) -> int:
        return sum(len(scene.clips) for scene in self.scenes)


@dataclass(frozen=True)
class Preflight:
    destination: str
    scene_count: int
    clip_count: int
    unique_source_count: int
    total_bytes: int
    already_local_bytes: int
    transfer_bytes: int
    free_bytes: int
    warnings: tuple[str, ...]
    already_local_count: int
    transfer_count: int


def fetch_import_plan(api_url: str, project_id: int) -> dict:
    url = f"{api_url.rstrip('/')}/api/projects/{project_id}/import-plan"
    with urlopen(url, timeout=30) as response:
        return json.load(response)


def fetch_projects(api_url: str) -> list[dict]:
    """Return the VRBE project list as {id, title, scene_count, ...} dicts."""
    with urlopen(f"{api_url.rstrip('/')}/api/projects", timeout=30) as response:
        return json.load(response)


def nas_windows_path(server_path: str, server_prefix: str, windows_root: str) -> str:
    prefix = server_prefix.rstrip("/")
    if server_path != prefix and not server_path.startswith(prefix + "/"):
        raise ValueError(f"{server_path} is outside the NAS mount {prefix}")
    parts = [part for part in server_path[len(prefix):].split("/") if part]
    return str(PureWindowsPath(windows_root).joinpath(*parts))


def safe_name(text: str) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|]+', "-", text).strip(" .")
    return cleaned or "untitled"


def build_plan(raw: dict, *, server_prefix: str, windows_root: str) -> ImportPlan:
    warnings: list[str] = []
    sources: dict[int, SourceFile] = {}
    for item in raw["sources"]:
        filename = item["filename"]
        extension = PurePosixPath(filename).suffix.lower()
        if extension not in SUPPORTED_EXTENSIONS.get(item["media_type"], frozenset()):
            warnings.append(f"Skipped unsupported media {filename} (type {item['media_type']})")
            continue
        sha256 = item["sha256"]
        sources[item["video_id"]] = SourceFile(
            video_id=item["video_id"],
            media_type=item["media_type"],
            filename=filename,
            size_bytes=item["size_bytes"],
            sha256=sha256,
            fps=item["fps"],
            nas_windows_path=nas_windows_path(item["nas_path"], server_prefix, windows_root),
            # Content-keyed name: GoPro files repeat basenames across folders.
            local_name=f"{sha256[:16]}_{safe_name(filename)}",
        )

    scenes: list[SceneBin] = []
    for number, scene in enumerate(raw["scenes"], start=1):
        clips: list[ClipItem] = []
        for clip in scene["clips"]:
            source = sources.get(clip["video_id"])
            if source is None:
                warnings.append(f"Skipped clip {clip['id']} in scene {number}: source {clip['video_id']} unsupported")
                continue
            name = f"S{number:02d}-C{len(clips) + 1:02d} {PurePosixPath(source.filename).stem}"
            if source.media_type == "image":
                clips.append(ClipItem(clip["id"], source.video_id, name, None, None))
                continue
            if not source.fps:
                warnings.append(f"Skipped clip {clip['id']}: {source.filename} has no frame rate")
                continue
            if clip["start_seconds"] is None or clip["end_seconds"] is None:
                warnings.append(f"Skipped clip {clip['id']}: missing start or end time")
                continue
            start_frame = round(clip["start_seconds"] * source.fps)
            end_frame = round(clip["end_seconds"] * source.fps)
            if end_frame <= start_frame:
                warnings.append(f"Skipped clip {clip['id']}: empty range in {source.filename}")
                continue
            clips.append(ClipItem(clip["id"], source.video_id, name, start_frame, end_frame))

        title = scene["title"] or f"Scene {number}"
        scenes.append(SceneBin(number, f"{number:02d} {safe_name(title)}", tuple(clips)))

    used_ids = {clip.video_id for scene in scenes for clip in scene.clips}
    return ImportPlan(
        project_id=raw["project"]["id"],
        project_title=raw["project"]["title"],
        scenes=scenes,
        sources={vid: src for vid, src in sources.items() if vid in used_ids},
        warnings=warnings,
    )


def project_folder_name(plan: ImportPlan) -> str:
    # Keyed by id, not title, so renaming a VRBE project does not orphan the manifest or re-copy media.
    return f"VRBE-{plan.project_id}"


def project_tag(project_id: int) -> str:
    return f"[VRBE {project_id}]"


def resolve_project_name(plan: ImportPlan) -> str:
    return f"{safe_name(plan.project_title)} {project_tag(plan.project_id)}"


def build_preflight(plan: ImportPlan, media_dir: Path, already_local: set[str], free_bytes: int) -> Preflight:
    total = sum(src.size_bytes for src in plan.sources.values())
    local = sum(src.size_bytes for src in plan.sources.values() if src.local_name in already_local)
    local_count = sum(1 for src in plan.sources.values() if src.local_name in already_local)
    return Preflight(
        destination=str(media_dir),
        scene_count=len(plan.scenes),
        clip_count=plan.clip_count,
        unique_source_count=len(plan.sources),
        total_bytes=total,
        already_local_bytes=local,
        transfer_bytes=total - local,
        free_bytes=free_bytes,
        warnings=tuple(plan.warnings),
        already_local_count=local_count,
        transfer_count=len(plan.sources) - local_count,
    )
