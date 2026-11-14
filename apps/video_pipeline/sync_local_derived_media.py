#!/usr/bin/env python3
"""
Populate local derived media from canonical NAS copies.

- Copies all thumbnails locally.
- Copies proxies in newest-recorded-first order.
- Updates videos.local_* metadata.
- Enforces local proxy capacity limit.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from sqlalchemy import select

from db import SessionLocal
from derived_media import (
    validate_local_media_mount,
    local_thumbnail_path,
    local_proxy_path,
    copy_verified,
    enforce_local_proxy_capacity,
)
from models import Video


def main() -> int:
    parser = argparse.ArgumentParser(description="Sync derived media from NAS to local NVMe")
    parser.add_argument("--limit-proxies", type=int, default=0, help="Copy at most N proxies (0 = all)")
    args = parser.parse_args()

    validate_local_media_mount()

    with SessionLocal() as db:
        thumbs = db.scalars(
            select(Video)
            .where(Video.has_thumbs.is_(True))
            .where(Video.thumbnail_path.is_not(None))
            .order_by(Video.id.asc())
        ).all()

        copied_thumbs = 0
        for video in thumbs:
            src = Path(video.thumbnail_path)
            if not src.exists() or not src.is_file():
                continue
            dst = local_thumbnail_path(video.sha256)
            copy_verified(src, dst)
            if video.local_thumbnail_path != str(dst):
                video.local_thumbnail_path = str(dst)
            copied_thumbs += 1

        proxies = db.scalars(
            select(Video)
            .where(Video.proxy_ready.is_(True))
            .where(Video.proxy_path.is_not(None))
            .order_by(Video.created_time.desc().nullslast(), Video.ingested_at.desc(), Video.id.desc())
        ).all()

        copied_proxies = 0
        for video in proxies:
            if args.limit_proxies and copied_proxies >= args.limit_proxies:
                break
            src = Path(video.proxy_path)
            if not src.exists() or not src.is_file():
                continue
            dst = local_proxy_path(video.id)
            copy_verified(src, dst)
            video.local_proxy_path = str(dst)
            copied_proxies += 1
            enforce_local_proxy_capacity(db)

        removed = enforce_local_proxy_capacity(db)
        db.commit()

    print(
        f"synced thumbnails={copied_thumbs} proxies={copied_proxies} "
        f"evicted={removed}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
