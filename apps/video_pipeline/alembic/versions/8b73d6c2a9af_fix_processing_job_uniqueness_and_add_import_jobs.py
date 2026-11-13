"""Fix processing job uniqueness and add import jobs.

Revision ID: 8b73d6c2a9af
Revises: 452f097d4207
Create Date: 2026-11-13 22:05:00.000000
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = "8b73d6c2a9af"
down_revision: Union[str, Sequence[str], None] = "452f097d4207"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("ALTER TABLE processing_jobs DROP CONSTRAINT IF EXISTS uq_processing_job_active")
    op.execute("DROP INDEX IF EXISTS ix_processing_job_active_only")
    op.execute(
        "CREATE UNIQUE INDEX ix_processing_job_active_only ON processing_jobs "
        "(import_id) WHERE status IN ('pending', 'running')"
    )

    op.create_table(
        "import_jobs",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("import_id", sa.String(length=36), nullable=False),
        sa.Column("source_device_id", sa.String(length=128), nullable=False),
        sa.Column("source_mount_point", sa.String(), nullable=False),
        sa.Column("project_id", sa.String(length=255), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="pending"),
        sa.Column("created_at", postgresql.TIMESTAMP(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", postgresql.TIMESTAMP(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("started_at", postgresql.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("finished_at", postgresql.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("total_files", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("total_bytes", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("completed_files", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("failed_files", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("duplicate_files", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("queue_characterization", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("processing_job_id", sa.Integer(), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("options", postgresql.JSON(astext_type=sa.Text()), nullable=True),
        sa.ForeignKeyConstraint(["processing_job_id"], ["processing_jobs.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_import_jobs_import_id", "import_jobs", ["import_id"], unique=True)
    op.create_index("ix_import_jobs_source_device_id", "import_jobs", ["source_device_id"], unique=False)
    op.create_index("ix_import_jobs_status", "import_jobs", ["status"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_import_jobs_status", table_name="import_jobs")
    op.drop_index("ix_import_jobs_source_device_id", table_name="import_jobs")
    op.drop_index("ix_import_jobs_import_id", table_name="import_jobs")
    op.drop_table("import_jobs")

    op.execute("DROP INDEX IF EXISTS ix_processing_job_active_only")
    op.create_unique_constraint(
        "uq_processing_job_active",
        "processing_jobs",
        ["import_id", "status"],
    )
