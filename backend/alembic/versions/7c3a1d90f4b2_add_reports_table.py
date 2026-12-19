"""add_reports_table

Revision ID: 7c3a1d90f4b2
Revises: 4e8f9a21b3c0
Create Date: 2026-12-12 18:15:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = '7c3a1d90f4b2'
down_revision: Union[str, Sequence[str], None] = '4e8f9a21b3c0'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'reports',
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('owner_id', sa.UUID(), nullable=False),
        sa.Column('project_id', sa.UUID(), nullable=True),
        sa.Column('document_id', sa.UUID(), nullable=True),
        sa.Column('title', sa.String(length=200), nullable=False),
        sa.Column('category', sa.String(length=48), server_default='general_ai', nullable=False),
        sa.Column('status', sa.String(length=32), server_default='generating', nullable=False),
        sa.Column('instructions', sa.Text(), nullable=True),
        sa.Column('content_markdown', sa.Text(), nullable=True),
        sa.Column(
            'citations',
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column('used_rag', sa.Boolean(), server_default='false', nullable=False),
        sa.Column('grounding_status', sa.String(length=32), nullable=True),
        sa.Column('provider', sa.String(length=64), nullable=True),
        sa.Column('model', sa.String(length=128), nullable=True),
        sa.Column('logical_model', sa.String(length=128), nullable=True),
        sa.Column(
            'token_usage',
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column('latency_ms', sa.Float(), nullable=True),
        sa.Column('error_code', sa.String(length=64), nullable=True),
        sa.Column('error_message', sa.Text(), nullable=True),
        sa.Column('generated_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['document_id'], ['documents.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['owner_id'], ['users.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_reports_owner_id', 'reports', ['owner_id'], unique=False)
    op.create_index('ix_reports_project_id', 'reports', ['project_id'], unique=False)
    op.create_index('ix_reports_document_id', 'reports', ['document_id'], unique=False)
    op.create_index('ix_reports_category', 'reports', ['category'], unique=False)
    op.create_index('ix_reports_status', 'reports', ['status'], unique=False)
    op.create_index('ix_reports_created_at', 'reports', ['created_at'], unique=False)
    op.create_index('ix_reports_owner_created', 'reports', ['owner_id', 'created_at'], unique=False)


def downgrade() -> None:
    op.drop_index('ix_reports_owner_created', table_name='reports')
    op.drop_index('ix_reports_created_at', table_name='reports')
    op.drop_index('ix_reports_status', table_name='reports')
    op.drop_index('ix_reports_category', table_name='reports')
    op.drop_index('ix_reports_document_id', table_name='reports')
    op.drop_index('ix_reports_project_id', table_name='reports')
    op.drop_index('ix_reports_owner_id', table_name='reports')
    op.drop_table('reports')
