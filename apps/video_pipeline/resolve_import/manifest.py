"""Per-project JSON manifest recording copied sources and imported clip selections.

Reruns use it to skip work. It is a plain file in the project folder, not a database.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from .plan import ClipItem, ImportPlan, SceneBin, SourceFile

MANIFEST_NAME = "import_manifest.json"


def load_manifest(project_dir: Path, project_id: int) -> dict:
    path = project_dir / MANIFEST_NAME
    if not path.exists():
        return {"version": 1, "project_id": project_id, "resolve_project": None, "sources": {}, "clips": {}}
    return json.loads(path.read_text(encoding="utf-8"))


def save_manifest(project_dir: Path, manifest: dict) -> None:
    project_dir.mkdir(parents=True, exist_ok=True)
    path = project_dir / MANIFEST_NAME
    partial = path.with_name(MANIFEST_NAME + ".tmp")
    partial.write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8")
    os.replace(partial, path)


def is_downloaded(media_dir: Path, source: SourceFile, manifest: dict) -> bool:
    """A file counts as downloaded only if the manifest recorded it and its size matches."""
    path = media_dir / source.local_name
    return source.local_name in manifest["sources"] and path.is_file() and path.stat().st_size == source.size_bytes


def pending_clips(plan: ImportPlan, manifest: dict) -> list[tuple[SceneBin, ClipItem]]:
    done = manifest["clips"]
    return [(scene, clip) for scene in plan.scenes for clip in scene.clips if str(clip.clip_id) not in done]


def orphan_clip_ids(plan: ImportPlan, manifest: dict) -> list[str]:
    """Clip selections imported earlier that VRBE no longer lists. They are reported, never deleted."""
    current = {str(clip.clip_id) for scene in plan.scenes for clip in scene.clips}
    return sorted(key for key in manifest["clips"] if key not in current)
