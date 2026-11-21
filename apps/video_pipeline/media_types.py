"""Shared media-type rules for ingestion, discovery, and the pipeline.

Still images (JPG/JPEG/PNG) use the same videos table and import workflow as
video files. Camera THMBNL folders hold small video posters, not photos, so
any path with a THMBNL directory component is excluded everywhere.
"""

from pathlib import PurePath

MEDIA_TYPE_VIDEO = "video"
MEDIA_TYPE_IMAGE = "image"

VIDEO_EXTENSIONS = frozenset({".mp4", ".mov", ".mkv", ".avi", ".m4v"})
IMAGE_EXTENSIONS = frozenset({".jpg", ".jpeg", ".png"})
SUPPORTED_EXTENSIONS = VIDEO_EXTENSIONS | IMAGE_EXTENSIONS

EXCLUDED_DIR_NAMES = frozenset({"thmbnl"})

# Timeline length for a still image placed in a scene, editable per clip.
IMAGE_DEFAULT_DURATION_S = 5.0
MAX_IMAGE_DURATION_S = 3600.0


def is_excluded_path(path: str) -> bool:
    """True for files inside a THMBNL poster directory (case-insensitive)."""
    return any(part.lower() in EXCLUDED_DIR_NAMES for part in PurePath(path).parent.parts)


def media_type_for_path(path: str) -> str | None:
    """Return 'video', 'image', or None for unsupported or excluded files."""
    if is_excluded_path(path):
        return None
    ext = PurePath(path).suffix.lower()
    if ext in VIDEO_EXTENSIONS:
        return MEDIA_TYPE_VIDEO
    if ext in IMAGE_EXTENSIONS:
        return MEDIA_TYPE_IMAGE
    return None
