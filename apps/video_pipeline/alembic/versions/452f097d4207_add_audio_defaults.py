"""add_audio_defaults

Revision ID: 452f097d4207
Revises: 9dd7f1b3db28
Create Date: 2026-11-03 13:35:33.249575

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = '452f097d4207'
down_revision: Union[str, Sequence[str], None] = '9dd7f1b3db28'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    # Add server defaults for audio and review columns
    op.alter_column('videos', 'has_transcript',
               existing_type=sa.Boolean(),
               nullable=False,
               server_default=sa.false(),
               existing_server_default=None)
    
    op.alter_column('videos', 'transcript_reason',
               existing_type=sa.String(),
               nullable=False,
               server_default=sa.text("'pending'"),
               existing_server_default=sa.text("'pending'::character varying"))
    
    op.alter_column('videos', 'review_status',
               existing_type=sa.String(),
               nullable=False,
               server_default=sa.text("'unassigned'"),
               existing_server_default=sa.text("'unassigned'::character varying"))
    


def downgrade() -> None:
    """Downgrade schema."""
    # Remove server defaults for audio and review columns
    op.alter_column('videos', 'review_status',
               existing_type=sa.String(),
               nullable=False,
               server_default=None,
               existing_server_default=sa.text("'unassigned'"))
    
    op.alter_column('videos', 'transcript_reason',
               existing_type=sa.String(),
               nullable=False,
               server_default=None,
               existing_server_default=sa.text("'pending'"))
    
    op.alter_column('videos', 'has_transcript',
               existing_type=sa.Boolean(),
               nullable=False,
               server_default=None,
               existing_server_default=sa.false())
    
