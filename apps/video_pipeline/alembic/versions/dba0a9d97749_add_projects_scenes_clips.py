"""add_projects_scenes_clips

Revision ID: dba0a9d97749
Revises: 5b471f8140f4
Create Date: 2026-04-05 19:05:22.643724

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'dba0a9d97749'
down_revision: Union[str, Sequence[str], None] = '5b471f8140f4'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # projects
    op.create_table(
        'projects',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('title', sa.Text(), nullable=False),
        sa.Column('description', sa.Text(), nullable=True),
        sa.Column('created_at', sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column('updated_at', sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.func.now()),
    )

    # project_scenes
    op.create_table(
        'project_scenes',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('project_id', sa.Integer(), sa.ForeignKey('projects.id', ondelete='CASCADE'), nullable=False),
        sa.Column('sort_order', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('title', sa.Text(), nullable=False, server_default=''),
        sa.Column('script_text', sa.Text(), nullable=True),
        sa.Column('notes', sa.Text(), nullable=True),
        sa.Column('created_at', sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column('updated_at', sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index('ix_project_scenes_project_order', 'project_scenes', ['project_id', 'sort_order'])

    # scene_clips
    op.create_table(
        'scene_clips',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('scene_id', sa.Integer(), sa.ForeignKey('project_scenes.id', ondelete='CASCADE'), nullable=False),
        sa.Column('video_id', sa.Integer(), sa.ForeignKey('videos.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('start_s', sa.Float(), nullable=False),
        sa.Column('end_s', sa.Float(), nullable=False),
        sa.Column('clip_type', sa.String(16), nullable=False, server_default='B-roll'),
        sa.Column('sort_order', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('note', sa.Text(), nullable=True),
        sa.Column('created_at', sa.TIMESTAMP(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index('ix_scene_clips_scene_order', 'scene_clips', ['scene_id', 'sort_order'])


def downgrade() -> None:
    op.drop_table('scene_clips')
    op.drop_table('project_scenes')
    op.drop_table('projects')
    op.add_column('videos', sa.Column('project_title', sa.TEXT(), autoincrement=False, nullable=True))
    # ### end Alembic commands ###
