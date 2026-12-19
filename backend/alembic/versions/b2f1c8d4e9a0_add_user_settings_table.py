"""add_user_settings_table

Revision ID: b2f1c8d4e9a0
Revises: 9a4c2e18d7b1
Create Date: 2026-12-12 18:45:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = 'b2f1c8d4e9a0'
down_revision: Union[str, Sequence[str], None] = '9a4c2e18d7b1'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'user_settings',
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('user_id', sa.UUID(), nullable=False),
        sa.Column('preferred_ai_provider', sa.String(length=64), nullable=True),
        sa.Column('preferred_ai_model', sa.String(length=128), nullable=True),
        sa.Column('theme_preference', sa.String(length=16), server_default='dark', nullable=False),
        sa.Column('in_app_notifications_enabled', sa.Boolean(), server_default='true', nullable=False),
        sa.Column('document_status_alerts', sa.Boolean(), server_default='true', nullable=False),
        sa.Column('agent_completion_alerts', sa.Boolean(), server_default='true', nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('user_id'),
    )
    op.create_index('ix_user_settings_user_id', 'user_settings', ['user_id'], unique=True)


def downgrade() -> None:
    op.drop_index('ix_user_settings_user_id', table_name='user_settings')
    op.drop_table('user_settings')
