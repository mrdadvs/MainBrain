"""Add audio detection and review status fields

Revision ID: 9dd7f1b3db28
Revises: 2e8f5a3c1b9d
Create Date: 2026-11-02 21:32:32.193928

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = '9dd7f1b3db28'
down_revision: Union[str, Sequence[str], None] = '2e8f5a3c1b9d'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    # Add new columns to videos table for audio detection and review status
    op.add_column('videos', sa.Column('has_audio_stream', sa.Boolean(), nullable=True))
    op.add_column('videos', sa.Column('transcript_reason', sa.String(), server_default='pending', nullable=False))
    op.add_column('videos', sa.Column('review_status', sa.String(), server_default='unassigned', nullable=False))


def downgrade() -> None:
    """Downgrade schema."""
    # Remove new columns from videos table
    op.drop_column('videos', 'review_status')
    op.drop_column('videos', 'transcript_reason')
    op.drop_column('videos', 'has_audio_stream')
