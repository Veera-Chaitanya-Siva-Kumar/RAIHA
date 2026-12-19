"""add_agents_and_executions

Revision ID: 4e8f9a21b3c0
Revises: 0c9f31d8a4b2
Create Date: 2026-12-12 14:15:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = '4e8f9a21b3c0'
down_revision: Union[str, Sequence[str], None] = '0c9f31d8a4b2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'agents',
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('owner_id', sa.UUID(), nullable=False),
        sa.Column('project_id', sa.UUID(), nullable=True),
        sa.Column('name', sa.String(length=120), nullable=False),
        sa.Column('description', sa.Text(), nullable=True),
        sa.Column('agent_type', sa.String(length=40), server_default='general', nullable=False),
        sa.Column('system_prompt', sa.Text(), nullable=False),
        sa.Column('provider', sa.String(length=64), nullable=True),
        sa.Column('model', sa.String(length=128), nullable=True),
        sa.Column('temperature', sa.Float(), server_default='0.3', nullable=False),
        sa.Column('max_output_tokens', sa.Integer(), server_default='2048', nullable=False),
        sa.Column(
            'enabled_tools',
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column('is_enabled', sa.Boolean(), server_default='true', nullable=False),
        sa.Column('template_key', sa.String(length=64), nullable=True),
        sa.Column('execution_count', sa.Integer(), server_default='0', nullable=False),
        sa.Column('last_executed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['owner_id'], ['users.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('owner_id', 'name', name='uq_agents_owner_name'),
    )
    op.create_index('ix_agents_owner_id', 'agents', ['owner_id'], unique=False)
    op.create_index('ix_agents_project_id', 'agents', ['project_id'], unique=False)
    op.create_index('ix_agents_is_enabled', 'agents', ['is_enabled'], unique=False)
    op.create_index('ix_agents_owner_updated', 'agents', ['owner_id', 'updated_at'], unique=False)

    op.create_table(
        'agent_executions',
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('agent_id', sa.UUID(), nullable=True),
        sa.Column('owner_id', sa.UUID(), nullable=False),
        sa.Column('project_id', sa.UUID(), nullable=True),
        sa.Column('document_id', sa.UUID(), nullable=True),
        sa.Column('agent_name', sa.String(length=120), nullable=False),
        sa.Column('agent_type', sa.String(length=40), nullable=False),
        sa.Column('task_input', sa.Text(), nullable=False),
        sa.Column('status', sa.String(length=32), server_default='running', nullable=False),
        sa.Column('provider', sa.String(length=64), nullable=True),
        sa.Column('model', sa.String(length=128), nullable=True),
        sa.Column('logical_model', sa.String(length=128), nullable=True),
        sa.Column('used_rag', sa.Boolean(), server_default='false', nullable=False),
        sa.Column('grounding_status', sa.String(length=32), nullable=True),
        sa.Column(
            'tools_used',
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column('output_text', sa.Text(), nullable=True),
        sa.Column(
            'citations',
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            'tool_trace',
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            'token_usage',
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column('latency_ms', sa.Float(), nullable=True),
        sa.Column('error_code', sa.String(length=64), nullable=True),
        sa.Column('error_message', sa.Text(), nullable=True),
        sa.Column('started_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('completed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['agent_id'], ['agents.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['document_id'], ['documents.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['owner_id'], ['users.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_agent_executions_agent_id', 'agent_executions', ['agent_id'], unique=False)
    op.create_index('ix_agent_executions_owner_id', 'agent_executions', ['owner_id'], unique=False)
    op.create_index('ix_agent_executions_project_id', 'agent_executions', ['project_id'], unique=False)
    op.create_index('ix_agent_executions_status', 'agent_executions', ['status'], unique=False)
    op.create_index('ix_agent_executions_owner_started', 'agent_executions', ['owner_id', 'started_at'], unique=False)


def downgrade() -> None:
    op.drop_index('ix_agent_executions_owner_started', table_name='agent_executions')
    op.drop_index('ix_agent_executions_status', table_name='agent_executions')
    op.drop_index('ix_agent_executions_project_id', table_name='agent_executions')
    op.drop_index('ix_agent_executions_owner_id', table_name='agent_executions')
    op.drop_index('ix_agent_executions_agent_id', table_name='agent_executions')
    op.drop_table('agent_executions')

    op.drop_index('ix_agents_owner_updated', table_name='agents')
    op.drop_index('ix_agents_is_enabled', table_name='agents')
    op.drop_index('ix_agents_project_id', table_name='agents')
    op.drop_index('ix_agents_owner_id', table_name='agents')
    op.drop_table('agents')
