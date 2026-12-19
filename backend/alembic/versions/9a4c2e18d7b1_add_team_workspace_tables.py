"""add_team_workspace_tables

Revision ID: 9a4c2e18d7b1
Revises: 7c3a1d90f4b2
Create Date: 2026-12-12 18:30:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = '9a4c2e18d7b1'
down_revision: Union[str, Sequence[str], None] = '7c3a1d90f4b2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'teams',
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('name', sa.String(length=150), nullable=False),
        sa.Column('slug', sa.String(length=160), nullable=False),
        sa.Column('created_by_user_id', sa.UUID(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['created_by_user_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('slug'),
    )
    op.create_index('ix_teams_slug', 'teams', ['slug'], unique=True)
    op.create_index('ix_teams_created_by_user_id', 'teams', ['created_by_user_id'], unique=False)

    op.create_table(
        'team_members',
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('team_id', sa.UUID(), nullable=False),
        sa.Column('user_id', sa.UUID(), nullable=False),
        sa.Column('role', sa.String(length=24), server_default='member', nullable=False),
        sa.Column('status', sa.String(length=24), server_default='active', nullable=False),
        sa.Column('invited_by_user_id', sa.UUID(), nullable=True),
        sa.Column('joined_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['invited_by_user_id'], ['users.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['team_id'], ['teams.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('team_id', 'user_id', name='uq_team_members_team_user'),
    )
    op.create_index('ix_team_members_team_id', 'team_members', ['team_id'], unique=False)
    op.create_index('ix_team_members_user_id', 'team_members', ['user_id'], unique=False)
    op.create_index('ix_team_members_team_role', 'team_members', ['team_id', 'role'], unique=False)

    op.create_table(
        'team_invitations',
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('team_id', sa.UUID(), nullable=False),
        sa.Column('invited_by_user_id', sa.UUID(), nullable=False),
        sa.Column('accepted_by_user_id', sa.UUID(), nullable=True),
        sa.Column('email', sa.String(length=320), nullable=False),
        sa.Column('role', sa.String(length=24), server_default='member', nullable=False),
        sa.Column('token_hash', sa.String(length=64), nullable=False),
        sa.Column('status', sa.String(length=24), server_default='pending', nullable=False),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('responded_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('resend_count', sa.Integer(), server_default='0', nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['accepted_by_user_id'], ['users.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['invited_by_user_id'], ['users.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['team_id'], ['teams.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('token_hash'),
    )
    op.create_index('ix_team_invitations_team_id', 'team_invitations', ['team_id'], unique=False)
    op.create_index('ix_team_invitations_invited_by_user_id', 'team_invitations', ['invited_by_user_id'], unique=False)
    op.create_index('ix_team_invitations_email', 'team_invitations', ['email'], unique=False)
    op.create_index('ix_team_invitations_token_hash', 'team_invitations', ['token_hash'], unique=True)
    op.create_index('ix_team_invitations_expires_at', 'team_invitations', ['expires_at'], unique=False)
    op.create_index('ix_team_invitations_team_status', 'team_invitations', ['team_id', 'status'], unique=False)
    op.create_index(
        'uq_team_invitations_active_pending',
        'team_invitations',
        ['team_id', 'email'],
        unique=True,
        postgresql_where=sa.text("status = 'pending'"),
    )

    op.create_table(
        'team_audit_logs',
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('team_id', sa.UUID(), nullable=False),
        sa.Column('actor_user_id', sa.UUID(), nullable=True),
        sa.Column('actor_name', sa.String(length=150), nullable=False),
        sa.Column('action', sa.String(length=64), nullable=False),
        sa.Column('target_email', sa.String(length=320), nullable=True),
        sa.Column('target_name', sa.String(length=150), nullable=True),
        sa.Column('detail', sa.Text(), nullable=False),
        sa.Column(
            'metadata_json',
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['actor_user_id'], ['users.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['team_id'], ['teams.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_team_audit_logs_team_id', 'team_audit_logs', ['team_id'], unique=False)
    op.create_index('ix_team_audit_logs_action', 'team_audit_logs', ['action'], unique=False)
    op.create_index('ix_team_audit_logs_team_created', 'team_audit_logs', ['team_id', 'created_at'], unique=False)


def downgrade() -> None:
    op.drop_index('ix_team_audit_logs_team_created', table_name='team_audit_logs')
    op.drop_index('ix_team_audit_logs_action', table_name='team_audit_logs')
    op.drop_index('ix_team_audit_logs_team_id', table_name='team_audit_logs')
    op.drop_table('team_audit_logs')

    op.drop_index('uq_team_invitations_active_pending', table_name='team_invitations')
    op.drop_index('ix_team_invitations_team_status', table_name='team_invitations')
    op.drop_index('ix_team_invitations_expires_at', table_name='team_invitations')
    op.drop_index('ix_team_invitations_token_hash', table_name='team_invitations')
    op.drop_index('ix_team_invitations_email', table_name='team_invitations')
    op.drop_index('ix_team_invitations_invited_by_user_id', table_name='team_invitations')
    op.drop_index('ix_team_invitations_team_id', table_name='team_invitations')
    op.drop_table('team_invitations')

    op.drop_index('ix_team_members_team_role', table_name='team_members')
    op.drop_index('ix_team_members_user_id', table_name='team_members')
    op.drop_index('ix_team_members_team_id', table_name='team_members')
    op.drop_table('team_members')

    op.drop_index('ix_teams_created_by_user_id', table_name='teams')
    op.drop_index('ix_teams_slug', table_name='teams')
    op.drop_table('teams')
