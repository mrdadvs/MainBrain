"""Still-image ingestion (JPG/JPEG/PNG) for the shared videos table.

Images reuse the sha256 dedupe, derived-media thumbnail paths, and verified NAS
copy used for videos. Whisper, scene detection, and proxies are not applicable
to still photos, so those fields are set to their not-applicable values rather
than treated as failures. Originals are read in place and never modified.
"""

import json
import logging
import os
from datetime import datetime, timezone
from pathlib import Path

from PIL import Image, ImageOps
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from db import SessionLocal
from derived_media import (
    copy_verified,
    local_thumbnail_path,
    nas_thumbnail_path,
    validate_local_media_mount,
)
from media_types import MEDIA_TYPE_IMAGE
from models import Video
from util_ffmpeg import sha256_file

logger = logging.getLogger(__name__)

TRANSCRIPT_NOT_APPLICABLE = "not_applicable"
THUMBNAIL_MAX_SIDE = 480
THUMBNAIL_QUALITY = 85

NAS_RAW_ROOT = Path(os.getenv("MB_INBOX", "/mnt/nas/media/raw_media"))
IMPORT_MANIFEST_FILENAME = "import-manifest.json"

EXIF_ORIENTATION_TAG = 0x0112
EXIF_DATETIME_TAG = 0x0132
EXIF_IFD_POINTER_TAG = 0x8769
EXIF_DATETIME_ORIGINAL_TAG = 0x9003
# Orientations 5-8 are rotated 90 degrees, so display width and height swap.
ORIENTATIONS_SWAPPING_AXES = {5, 6, 7, 8}


def _parse_exif_datetime(value) -> datetime | None:
    if not value:
        return None
    try:
        # EXIF stores camera wall-clock time without a zone; keep it as UTC so
        # the calendar date matches the time shown on the camera.
        parsed = datetime.strptime(str(value).strip().rstrip("\x00"), "%Y:%m:%d %H:%M:%S")
    except ValueError:
        return None
    return parsed.replace(tzinfo=timezone.utc)


def read_image_info(path: str) -> dict:
    """Return display width/height, raw EXIF orientation, and capture date."""
    stat = os.stat(path)
    with Image.open(path) as img:
        width, height = img.size
        exif = img.getexif()

    orientation = exif.get(EXIF_ORIENTATION_TAG, 1)
    try:
        orientation = int(orientation)
    except (TypeError, ValueError):
        orientation = 1
    if orientation in ORIENTATIONS_SWAPPING_AXES:
        width, height = height, width

    exif_ifd = exif.get_ifd(EXIF_IFD_POINTER_TAG) if exif else {}
    capture_date = (
        _parse_exif_datetime(exif_ifd.get(EXIF_DATETIME_ORIGINAL_TAG))
        or _parse_exif_datetime(exif.get(EXIF_DATETIME_TAG))
        or datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc)
    )
    return {
        "width": width,
        "height": height,
        "orientation": orientation,
        "capture_date": capture_date,
    }


def _source_label(path: str) -> str | None:
    """Return the source device recorded in the import manifest, if any."""
    try:
        rel_parts = Path(path).relative_to(NAS_RAW_ROOT).parts
    except ValueError:
        return None
    if len(rel_parts) < 2:
        return None
    manifest = NAS_RAW_ROOT / rel_parts[0] / IMPORT_MANIFEST_FILENAME
    try:
        return json.loads(manifest.read_text(encoding="utf-8")).get("source_device_id") or None
    except (OSError, ValueError):
        return None


def ingest_image(path: str) -> Video:
    sha = sha256_file(path)
    size_bytes = int(os.stat(path).st_size)
    info = read_image_info(path)

    with SessionLocal() as db:
        existing = db.scalar(select(Video).where(Video.sha256 == sha))
        if existing:
            return existing

        video = Video(
            path=path,
            sha256=sha,
            size_bytes=size_bytes,
            media_type=MEDIA_TYPE_IMAGE,
            duration_s=None,
            width=info["width"],
            height=info["height"],
            fps=None,
            created_time=info["capture_date"],
            original_filename=Path(path).name,
            source_label=_source_label(path),
            capture_date=info["capture_date"],
            orientation=info["orientation"],
            has_audio_stream=False,
            transcript_reason=TRANSCRIPT_NOT_APPLICABLE,
            has_transcript=True,
            has_scenes=True,
            has_thumbs=False,
            proxy_ready=False,
        )
        db.add(video)
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            existing = db.scalar(select(Video).where(Video.sha256 == sha))
            if existing:
                return existing
            raise
        db.refresh(video)
        return video


def make_image_thumbnail(source: str, out_path: Path) -> None:
    """Write an orientation-corrected JPEG thumbnail; the source is not modified."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(source) as img:
        oriented = ImageOps.exif_transpose(img)
        if oriented.mode not in ("RGB", "L"):
            oriented = oriented.convert("RGB")
        oriented.thumbnail((THUMBNAIL_MAX_SIDE, THUMBNAIL_MAX_SIDE), Image.Resampling.LANCZOS)
        oriented.save(out_path, "JPEG", quality=THUMBNAIL_QUALITY, optimize=True)


def process_image(path: str) -> Video:
    """Ingest one still image and generate its thumbnail. Idempotent per sha256."""
    validate_local_media_mount()
    video = ingest_image(path)
    if video.has_thumbs and video.thumbnail_path and Path(video.thumbnail_path).is_file():
        return video

    poster_local = local_thumbnail_path(video.sha256)
    poster_nas = nas_thumbnail_path(video.sha256)
    make_image_thumbnail(path, poster_local)
    copy_verified(poster_local, poster_nas)

    with SessionLocal() as db:
        v = db.get(Video, video.id)
        v.thumbnail_path = str(poster_nas)
        v.local_thumbnail_path = str(poster_local)
        v.has_thumbs = True
        db.commit()
        db.refresh(v)
        return v
