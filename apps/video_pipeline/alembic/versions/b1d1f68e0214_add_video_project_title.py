"""Add videos.project_title column if missing.

Revision ID: b1d1f68e0214
Revises: 8b73d6c2a9af
Create Date: 2026-11-13 22:28:00.000000
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "b1d1f68e0214"
down_revision: Union[str, Sequence[str], None] = "8b73d6c2a9af"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("ALTER TABLE videos ADD COLUMN IF NOT EXISTS project_title VARCHAR")


def downgrade() -> None:
    op.drop_column("videos", "project_title")
