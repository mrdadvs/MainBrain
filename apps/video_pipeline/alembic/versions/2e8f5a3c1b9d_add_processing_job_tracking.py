"""Add processing job tracking tables.

Revision ID: 2e8f5a3c1b9d
Revises: dba0a9d97749
Create Date: 2026-11-02 10:00:00.000000

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision = '2e8f5a3c1b9d'
down_revision = 'dba0a9d97749'
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Create processing_jobs table
    op.create_table(
        'processing_jobs',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('import_id', sa.String(36), nullable=False),
        sa.Column('status', sa.String(32), nullable=False, server_default='pending'),
        sa.Column('created_at', postgresql.TIMESTAMP(timezone=True), server_default=sa.func.now()),
        sa.Column('started_at', postgresql.TIMESTAMP(timezone=True), nullable=True),
        sa.Column('finished_at', postgresql.TIMESTAMP(timezone=True), nullable=True),
        sa.Column('total_items', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('completed_items', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('failed_items', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('skipped_items', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('last_error', sa.Text(), nullable=True),
        sa.Column('options', postgresql.JSON(astext_type=sa.Text()), nullable=True),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('import_id', 'status', name='uq_processing_job_active'),
    )
    op.create_index('ix_processing_jobs_import_id', 'processing_jobs', ['import_id'])
    
    # Add partial unique index to prevent duplicate ACTIVE (pending or running) jobs
    # This ensures only one pending OR running job can exist per import_id
    # (but completed/failed/cancelled jobs don't prevent new ones)
    op.execute(
        "CREATE UNIQUE INDEX ix_processing_job_active_only ON processing_jobs "
        "(import_id) WHERE status IN ('pending', 'running')"
    )

    # Create processing_job_items table
    op.create_table(
        'processing_job_items',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('job_id', sa.Integer(), nullable=False),
        sa.Column('video_id', sa.Integer(), nullable=True),
        sa.Column('file_path', sa.String(), nullable=False),
        sa.Column('original_path', sa.String(), nullable=True),
        sa.Column('file_sha256', sa.String(64), nullable=True),
        sa.Column('status', sa.String(32), nullable=False, server_default='pending'),
        sa.Column('current_stage', sa.String(32), nullable=True),
        sa.Column('attempt_count', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('error_message', sa.Text(), nullable=True),
        sa.Column('started_at', postgresql.TIMESTAMP(timezone=True), nullable=True),
        sa.Column('finished_at', postgresql.TIMESTAMP(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint('id'),
        sa.ForeignKeyConstraint(['job_id'], ['processing_jobs.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['video_id'], ['videos.id'], ondelete='SET NULL'),
        sa.UniqueConstraint('job_id', 'file_path', name='uq_job_item_file'),
    )
    op.create_index('ix_processing_job_items_job_id', 'processing_job_items', ['job_id'])


def downgrade() -> None:
    op.drop_index('ix_processing_job_items_job_id', table_name='processing_job_items')
    op.drop_table('processing_job_items')
    # Drop partial index first (must exist before dropping table)
    op.drop_index('ix_processing_job_active_only', table_name='processing_jobs')
    op.drop_index('ix_processing_jobs_import_id', table_name='processing_jobs')
    op.drop_table('processing_jobs')
