#!/usr/bin/env python3
"""
Backfill videos.thumbnail_path/proxy_path/proxy_ready from existing derived assets.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from sqlalchemy import select

from db import SessionLocal
from models import Video

THUMBS_ROOT = Path("/mnt/nas/media/derived/thumbs")
PROXY_ROOT = Path("/mnt/nas/media/derived/proxies")


def main() -> int:
    parser = argparse.ArgumentParser(description="Backfill derived-media metadata onto videos rows")
    parser.add_argument("--limit", type=int, default=0, help="Max rows to inspect (0 = all)")
    parser.add_argument("--dry-run", action="store_true", help="Inspect only, do not write DB updates")
    args = parser.parse_args()

    with SessionLocal() as db:
        proxy_ids: set[int] = set()
        if PROXY_ROOT.exists():
            for entry in PROXY_ROOT.iterdir():
                if not entry.is_file() or entry.suffix.lower() != ".mp4":
                    continue
                try:
                    proxy_ids.add(int(entry.stem))
                except ValueError:
                    continue

        stmt = select(Video).order_by(Video.id.asc())
        if args.limit > 0:
            stmt = stmt.limit(args.limit)
        videos = db.scalars(stmt).all()

        updated = 0
        for video in videos:
            changed = False

            if video.has_thumbs:
                poster_str = str(THUMBS_ROOT / video.sha256 / "poster.jpg")
                if video.thumbnail_path != poster_str:
                    video.thumbnail_path = poster_str
                    changed = True

            if video.id in proxy_ids:
                proxy_path = PROXY_ROOT / f"{video.id}.mp4"
                proxy_str = str(proxy_path)
                if video.proxy_path != proxy_str:
                    video.proxy_path = proxy_str
                    changed = True
                if not video.proxy_ready:
                    video.proxy_ready = True
                    changed = True
            else:
                if video.proxy_ready:
                    video.proxy_ready = False
                    changed = True
                if video.proxy_path is not None:
                    video.proxy_path = None
                    changed = True

            if changed:
                updated += 1

        if args.dry_run:
            db.rollback()
            print(f"dry run: would update {updated} of {len(videos)} videos")
        else:
            db.commit()
            print(f"updated {updated} of {len(videos)} videos")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
