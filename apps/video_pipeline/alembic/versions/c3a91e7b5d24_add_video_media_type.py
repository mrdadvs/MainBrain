"""Add media_type and still-image metadata columns to videos.

media_type defaults to 'video' so existing rows keep their behavior. Still
photos use the same table with media_type='image', NULL duration_s and
NULL transcript/scene/proxy stages. No existing row is modified.

Revision ID: c3a91e7b5d24
Revises: 5d8e2a7f41c0
Create Date: 2026-11-16 09:00:00.000000
"""

from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
revision: str = "c3a91e7b5d24"
down_revision: Union[str, Sequence[str], None] = "5d8e2a7f41c0"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE videos ADD COLUMN IF NOT EXISTS media_type VARCHAR NOT NULL DEFAULT 'video'"
    )
    op.execute("ALTER TABLE videos ADD COLUMN IF NOT EXISTS original_filename VARCHAR")
    op.execute("ALTER TABLE videos ADD COLUMN IF NOT EXISTS source_label VARCHAR")
    op.execute("ALTER TABLE videos ADD COLUMN IF NOT EXISTS capture_date TIMESTAMPTZ")
    op.execute("ALTER TABLE videos ADD COLUMN IF NOT EXISTS orientation INTEGER")
    op.execute("""
        DO $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM pg_constraint WHERE conname = 'ck_videos_media_type'
            ) THEN
                ALTER TABLE videos ADD CONSTRAINT ck_videos_media_type
                    CHECK (media_type IN ('video', 'image'));
            END IF;
        END $$;
    """)


def downgrade() -> None:
    op.execute("ALTER TABLE videos DROP CONSTRAINT IF EXISTS ck_videos_media_type")
    op.execute("ALTER TABLE videos DROP COLUMN IF EXISTS orientation")
    op.execute("ALTER TABLE videos DROP COLUMN IF EXISTS capture_date")
    op.execute("ALTER TABLE videos DROP COLUMN IF EXISTS source_label")
    op.execute("ALTER TABLE videos DROP COLUMN IF EXISTS original_filename")
    op.execute("ALTER TABLE videos DROP COLUMN IF EXISTS media_type")
