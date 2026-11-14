"""Add local derived media path columns on videos.

Revision ID: 2b9cf53f6a9e
Revises: f6cc6a8db2a1
Create Date: 2026-11-14 17:40:00.000000
"""

from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
revision: str = "2b9cf53f6a9e"
down_revision: Union[str, Sequence[str], None] = "f6cc6a8db2a1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("ALTER TABLE videos ADD COLUMN IF NOT EXISTS local_thumbnail_path VARCHAR")
    op.execute("ALTER TABLE videos ADD COLUMN IF NOT EXISTS local_proxy_path VARCHAR")


def downgrade() -> None:
    op.drop_column("videos", "local_proxy_path")
    op.drop_column("videos", "local_thumbnail_path")
