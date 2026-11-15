from __future__ import annotations

import os
import shutil
import uuid
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import select
from sqlalchemy.orm import Session

from models import Video

load_dotenv()

LOCAL_MEDIA_MOUNT = Path(os.getenv("MB_LOCAL_MEDIA_MOUNT", "/mnt/mainbrain_media"))
LOCAL_DERIVED_ROOT = Path(os.getenv("MB_LOCAL_DERIVED_ROOT", str(LOCAL_MEDIA_MOUNT / "derived")))
LOCAL_THUMBS_ROOT = Path(os.getenv("MB_OUT_THUMBS_LOCAL", str(LOCAL_DERIVED_ROOT / "thumbnails")))
LOCAL_PROXIES_ROOT = Path(os.getenv("MB_OUT_PROXIES_LOCAL", str(LOCAL_DERIVED_ROOT / "proxies")))

NAS_DERIVED_ROOT = Path(os.getenv("MB_NAS_DERIVED_ROOT", "/mnt/nas/media/derived"))
NAS_THUMBS_ROOT = Path(os.getenv("MB_OUT_THUMBS_NAS", str(NAS_DERIVED_ROOT / "thumbs")))
NAS_PROXIES_ROOT = Path(os.getenv("MB_OUT_PROXIES_NAS", str(NAS_DERIVED_ROOT / "proxies")))

LOCAL_PROXY_MAX_BYTES = int(float(os.getenv("MB_LOCAL_PROXY_MAX_GIB", "80")) * (1024 ** 3))


def validate_local_media_mount() -> None:
    if not LOCAL_MEDIA_MOUNT.exists():
        raise RuntimeError(f"Local media mount does not exist: {LOCAL_MEDIA_MOUNT}")
    if not LOCAL_MEDIA_MOUNT.is_mount():
        raise RuntimeError(f"Local media mount is not mounted: {LOCAL_MEDIA_MOUNT}")
    LOCAL_THUMBS_ROOT.mkdir(parents=True, exist_ok=True)
    LOCAL_PROXIES_ROOT.mkdir(parents=True, exist_ok=True)


def local_thumbnail_path(sha256: str) -> Path:
    return LOCAL_THUMBS_ROOT / sha256 / "poster.jpg"


def nas_thumbnail_path(sha256: str) -> Path:
    return NAS_THUMBS_ROOT / sha256 / "poster.jpg"


def local_proxy_path(video_id: int) -> Path:
    return LOCAL_PROXIES_ROOT / f"{video_id}.mp4"


def nas_proxy_path(video_id: int) -> Path:
    return NAS_PROXIES_ROOT / f"{video_id}.mp4"


def ensure_parent(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)


def copy_verified(src: Path, dst: Path) -> None:
    if not src.exists() or not src.is_file():
        raise RuntimeError(f"Source asset missing: {src}")
    ensure_parent(dst)
    tmp = dst.with_name(f".{dst.name}.{uuid.uuid4().hex}.tmp")
    try:
        shutil.copy2(src, tmp)
        src_size = src.stat().st_size
        dst_size = tmp.stat().st_size
        if src_size != dst_size:
            raise RuntimeError(f"Copy verification failed for {src} -> {dst}: size mismatch")
        tmp.replace(dst)
    finally:
        if tmp.exists():
            tmp.unlink(missing_ok=True)


def enforce_local_proxy_capacity(db: Session) -> int:
    rows = db.execute(
        select(
            Video.id,
            Video.created_time,
            Video.ingested_at,
            Video.local_proxy_path,
            Video.proxy_path,
        )
        .where(Video.local_proxy_path.is_not(None))
    ).mappings().all()

    usage = 0
    present: list[dict] = []
    for row in rows:
        local_path = Path(row["local_proxy_path"])
        if not local_path.exists() or not local_path.is_file():
            video = db.get(Video, int(row["id"]))
            video.local_proxy_path = None
            continue
        size = local_path.stat().st_size
        usage += size
        present.append(
            {
                "id": int(row["id"]),
                "local_path": local_path,
                "nas_path": Path(row["proxy_path"]) if row["proxy_path"] else None,
                "sort_key": row["created_time"] or row["ingested_at"],
                "size": size,
            }
        )

    if usage <= LOCAL_PROXY_MAX_BYTES:
        return 0

    removed = 0
    present.sort(key=lambda r: (r["sort_key"] is None, r["sort_key"], r["id"]))
    for row in present:
        if usage <= LOCAL_PROXY_MAX_BYTES:
            break
        nas_path = row["nas_path"]
        if nas_path is None or not nas_path.exists() or not nas_path.is_file():
            continue
        row["local_path"].unlink(missing_ok=True)
        video = db.get(Video, row["id"])
        video.local_proxy_path = None
        usage -= row["size"]
        removed += 1
    return removed
