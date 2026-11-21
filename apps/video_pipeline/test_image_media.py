"""Still-image metadata and thumbnail generation. Pure Pillow/filesystem; no database."""
import hashlib
import os
from datetime import datetime, timezone
from pathlib import Path

from PIL import Image

import image_media
from media_types import media_type_for_path

EXIF_ORIENTATION = 0x0112
EXIF_IFD_POINTER = 0x8769
EXIF_DATETIME_ORIGINAL = 0x9003


def _write_jpeg(path: Path, size, orientation: int = 1, original: str | None = None) -> Path:
    exif = Image.Exif()
    exif[EXIF_ORIENTATION] = orientation
    if original:
        exif.get_ifd(EXIF_IFD_POINTER)[EXIF_DATETIME_ORIGINAL] = original
    Image.new("RGB", size, (200, 30, 30)).save(path, "JPEG", exif=exif.tobytes())
    return path


def test_read_image_info_swaps_dimensions_for_rotated_orientation_and_reads_capture_date(tmp_path):
    photo = _write_jpeg(tmp_path / "rotated.jpg", (6000, 4000), orientation=6,
                        original="2022:03:25 14:05:09")

    info = image_media.read_image_info(str(photo))

    assert (info["width"], info["height"]) == (4000, 6000)
    assert info["orientation"] == 6
    assert info["capture_date"] == datetime(2022, 3, 25, 14, 5, 9, tzinfo=timezone.utc)


def test_read_image_info_falls_back_to_file_mtime_without_exif_date(tmp_path):
    photo = _write_jpeg(tmp_path / "no_date.jpg", (640, 480))
    mtime = 1_650_000_000
    os.utime(photo, (mtime, mtime))

    info = image_media.read_image_info(str(photo))

    assert info["orientation"] == 1
    assert info["capture_date"] == datetime.fromtimestamp(mtime, tz=timezone.utc)


def test_thumbnail_applies_orientation_keeps_aspect_and_leaves_source_unchanged(tmp_path):
    source = _write_jpeg(tmp_path / "portrait.jpg", (600, 400), orientation=6)
    before = hashlib.sha256(source.read_bytes()).hexdigest()
    out = tmp_path / "thumbs" / "poster.jpg"

    image_media.make_image_thumbnail(str(source), out)

    with Image.open(out) as thumb:
        assert thumb.format == "JPEG"
        # 600x400 rotated to portrait, then scaled so the longest side is 480.
        assert thumb.size == (320, 480)
    assert hashlib.sha256(source.read_bytes()).hexdigest() == before


def test_thmbnl_posters_are_excluded_and_photo_extensions_are_recognized():
    assert media_type_for_path("/mnt/sdcard/PRIVATE/M4ROOT/THMBNL/C0001.JPG") is None
    assert media_type_for_path("/mnt/sdcard/DCIM/102MSDCF/DSC00001.JPG") == "image"
    assert media_type_for_path("/mnt/sdcard/DCIM/102MSDCF/DSC00001.png") == "image"
    assert media_type_for_path("/mnt/sdcard/DCIM/102MSDCF/notes.heic") is None
