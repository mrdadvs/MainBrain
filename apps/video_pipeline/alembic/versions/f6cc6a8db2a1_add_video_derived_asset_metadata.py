"""Add derived asset metadata columns on videos.

Revision ID: f6cc6a8db2a1
Revises: c62e11d4950e, b1d1f68e0214
Create Date: 2026-11-14 16:55:00.000000
"""

from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
revision: str = "f6cc6a8db2a1"
down_revision: Union[str, Sequence[str], None] = ("c62e11d4950e", "b1d1f68e0214")
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("ALTER TABLE videos ADD COLUMN IF NOT EXISTS thumbnail_path VARCHAR")
    op.execute("ALTER TABLE videos ADD COLUMN IF NOT EXISTS proxy_ready BOOLEAN NOT NULL DEFAULT FALSE")
    op.execute("ALTER TABLE videos ADD COLUMN IF NOT EXISTS proxy_path VARCHAR")


def downgrade() -> None:
    op.drop_column("videos", "proxy_path")
    op.drop_column("videos", "proxy_ready")
    op.drop_column("videos", "thumbnail_path")
