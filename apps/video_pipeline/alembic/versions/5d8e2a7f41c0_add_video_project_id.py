"""Add nullable videos.project_id FK and backfill unambiguous legacy titles.

project_title is kept for backward compatibility; project_id becomes the
authoritative video-to-project assignment. The backfill only assigns a video
when its normalized project_title matches exactly one project's normalized
title, so no other videos are assigned automatically.

Revision ID: 5d8e2a7f41c0
Revises: 2b9cf53f6a9e
Create Date: 2026-11-15 19:40:00.000000
"""

from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
revision: str = "5d8e2a7f41c0"
down_revision: Union[str, Sequence[str], None] = "2b9cf53f6a9e"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


_NORMALIZE = "regexp_replace(lower({col}), '[^a-z0-9]', '', 'g')"


def upgrade() -> None:
    op.execute(
        "ALTER TABLE videos ADD COLUMN IF NOT EXISTS project_id INTEGER "
        "REFERENCES projects(id) ON DELETE SET NULL"
    )
    op.execute("CREATE INDEX IF NOT EXISTS ix_videos_project_id ON videos (project_id)")

    op.execute(f"""
        UPDATE videos v
        SET project_id = p.id
        FROM projects p
        WHERE v.project_id IS NULL
          AND v.project_title IS NOT NULL
          AND {_NORMALIZE.format(col="p.title")} = {_NORMALIZE.format(col="v.project_title")}
          AND (
              SELECT COUNT(*) FROM projects p2
              WHERE {_NORMALIZE.format(col="p2.title")} = {_NORMALIZE.format(col="v.project_title")}
          ) = 1
    """)


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_videos_project_id")
    op.execute("ALTER TABLE videos DROP COLUMN IF EXISTS project_id")
