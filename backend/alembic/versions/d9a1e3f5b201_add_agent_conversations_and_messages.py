"""add_agent_conversations_and_messages

Revision ID: d9a1e3f5b201
Revises: c4e7f2a1d890
Create Date: 2026-12-12 19:35:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = 'd9a1e3f5b201'
down_revision: Union[str, Sequence[str], None] = 'c4e7f2a1d890'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'agent_conversations',
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('agent_id', sa.UUID(), nullable=False),
        sa.Column('owner_id', sa.UUID(), nullable=False),
        sa.Column('project_id', sa.UUID(), nullable=True),
        sa.Column('document_id', sa.UUID(), nullable=True),
        sa.Column('title', sa.String(length=200), server_default='New Conversation', nullable=False),
        sa.Column('timezone', sa.String(length=64), server_default='Asia/Kolkata', nullable=False),
        sa.Column('message_count', sa.Integer(), server_default='0', nullable=False),
        sa.Column('last_message_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['agent_id'], ['agents.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['owner_id'], ['users.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['document_id'], ['documents.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_agent_conversations_agent_id', 'agent_conversations', ['agent_id'], unique=False)
    op.create_index('ix_agent_conversations_owner_id', 'agent_conversations', ['owner_id'], unique=False)
    op.create_index('ix_agent_conversations_project_id', 'agent_conversations', ['project_id'], unique=False)
    op.create_index(
        'ix_agent_conversations_owner_agent_updated',
        'agent_conversations',
        ['owner_id', 'agent_id', 'updated_at'],
        unique=False,
    )

    op.create_table(
        'agent_messages',
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('conversation_id', sa.UUID(), nullable=False),
        sa.Column('owner_id', sa.UUID(), nullable=False),
        sa.Column('agent_id', sa.UUID(), nullable=True),
        sa.Column('execution_id', sa.UUID(), nullable=True),
        sa.Column('role', sa.String(length=16), nullable=False),
        sa.Column('content', sa.Text(), nullable=False),
        sa.Column('status', sa.String(length=32), server_default='completed', nullable=False),
        sa.Column('provider', sa.String(length=64), nullable=True),
        sa.Column('model', sa.String(length=128), nullable=True),
        sa.Column('logical_model', sa.String(length=128), nullable=True),
        sa.Column('used_rag', sa.Boolean(), server_default='false', nullable=False),
        sa.Column('grounding_status', sa.String(length=32), nullable=True),
        sa.Column('tools_used', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column('tool_trace', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column('citations', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column('web_sources', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column('token_usage', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column('latency_ms', sa.Float(), nullable=True),
        sa.Column('error_code', sa.String(length=64), nullable=True),
        sa.Column('error_message', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['conversation_id'], ['agent_conversations.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['owner_id'], ['users.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['agent_id'], ['agents.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['execution_id'], ['agent_executions.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_agent_messages_conversation_id', 'agent_messages', ['conversation_id'], unique=False)
    op.create_index('ix_agent_messages_owner_id', 'agent_messages', ['owner_id'], unique=False)
    op.create_index('ix_agent_messages_agent_id', 'agent_messages', ['agent_id'], unique=False)
    op.create_index('ix_agent_messages_execution_id', 'agent_messages', ['execution_id'], unique=False)
    op.create_index(
        'ix_agent_messages_conv_created',
        'agent_messages',
        ['conversation_id', 'created_at'],
        unique=False,
    )

    op.add_column('agent_executions', sa.Column('conversation_id', sa.UUID(), nullable=True))
    op.create_index('ix_agent_executions_conversation_id', 'agent_executions', ['conversation_id'], unique=False)
    op.create_foreign_key(
        'fk_agent_executions_conversation_id',
        'agent_executions',
        'agent_conversations',
        ['conversation_id'],
        ['id'],
        ondelete='SET NULL',
    )


def downgrade() -> None:
    op.drop_constraint('fk_agent_executions_conversation_id', 'agent_executions', type_='foreignkey')
    op.drop_index('ix_agent_executions_conversation_id', table_name='agent_executions')
    op.drop_column('agent_executions', 'conversation_id')

    op.drop_index('ix_agent_messages_conv_created', table_name='agent_messages')
    op.drop_index('ix_agent_messages_execution_id', table_name='agent_messages')
    op.drop_index('ix_agent_messages_agent_id', table_name='agent_messages')
    op.drop_index('ix_agent_messages_owner_id', table_name='agent_messages')
    op.drop_index('ix_agent_messages_conversation_id', table_name='agent_messages')
    op.drop_table('agent_messages')

    op.drop_index('ix_agent_conversations_owner_agent_updated', table_name='agent_conversations')
    op.drop_index('ix_agent_conversations_project_id', table_name='agent_conversations')
    op.drop_index('ix_agent_conversations_owner_id', table_name='agent_conversations')
    op.drop_index('ix_agent_conversations_agent_id', table_name='agent_conversations')
    op.drop_table('agent_conversations')
