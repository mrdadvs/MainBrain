#!/usr/bin/env python3
"""
Generate missing lightweight proxies for already-characterized videos.

Does not run transcription or scene detection.
"""

from __future__ import annotations

import argparse

from sqlalchemy import select

from db import SessionLocal
from models import Video
from pipeline import generate_proxy_only


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate missing 360p proxies for characterized videos")
    parser.add_argument("--limit", type=int, default=25, help="Maximum videos to process")
    args = parser.parse_args()

    with SessionLocal() as db:
        videos = db.scalars(
            select(Video)
            .where(Video.has_transcript.is_(True))
            .where(Video.has_scenes.is_(True))
            .where(Video.has_thumbs.is_(True))
            .where(Video.proxy_ready.is_(False))
            .order_by(Video.created_time.desc().nullslast(), Video.ingested_at.desc(), Video.id.desc())
        ).all()

    processed = 0
    for video in videos:
        if processed >= args.limit:
            break
        generate_proxy_only(video)
        processed += 1
        print(f"generated proxy for video {video.id}: {video.path}")

    print(f"done: generated {processed} proxy file(s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
