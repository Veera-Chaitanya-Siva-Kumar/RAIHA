"""extend_conversations_for_general_and_project_chat

Revision ID: e2b4f8c91a30
Revises: d9a1e3f5b201
Create Date: 2026-12-12 20:35:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = 'e2b4f8c91a30'
down_revision: Union[str, Sequence[str], None] = 'd9a1e3f5b201'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        'agent_conversations',
        sa.Column('scope', sa.String(length=24), server_default='agent', nullable=False),
    )
    op.alter_column(
        'agent_conversations',
        'agent_id',
        existing_type=sa.UUID(),
        nullable=True,
    )
    op.create_index('ix_agent_conversations_scope', 'agent_conversations', ['scope'], unique=False)
    op.create_index(
        'ix_agent_conversations_owner_scope_updated',
        'agent_conversations',
        ['owner_id', 'scope', 'updated_at'],
        unique=False,
    )
    op.create_check_constraint(
        'ck_agent_conversations_scope_targets',
        'agent_conversations',
        "(scope = 'agent' AND agent_id IS NOT NULL) OR "
        "(scope = 'general' AND agent_id IS NULL) OR "
        "(scope = 'project' AND agent_id IS NULL AND project_id IS NOT NULL)",
    )


def downgrade() -> None:
    op.drop_constraint('ck_agent_conversations_scope_targets', 'agent_conversations', type_='check')
    op.drop_index('ix_agent_conversations_owner_scope_updated', table_name='agent_conversations')
    op.drop_index('ix_agent_conversations_scope', table_name='agent_conversations')
    op.execute("DELETE FROM agent_conversations WHERE agent_id IS NULL")
    op.alter_column(
        'agent_conversations',
        'agent_id',
        existing_type=sa.UUID(),
        nullable=False,
    )
    op.drop_column('agent_conversations', 'scope')
