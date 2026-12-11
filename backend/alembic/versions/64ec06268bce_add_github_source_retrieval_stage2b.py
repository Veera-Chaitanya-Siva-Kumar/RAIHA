"""add_github_source_retrieval_stage2b

Revision ID: 64ec06268bce
Revises: d01a1baa8bc8
Create Date: 2026-12-11 17:47:44.873786

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = '64ec06268bce'
down_revision: Union[str, Sequence[str], None] = 'd01a1baa8bc8'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'github_blob_cleanup_tasks',
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('owner_id', sa.UUID(), nullable=False),
        sa.Column('repository_id', sa.UUID(), nullable=True),
        sa.Column('storage_key', sa.String(length=512), nullable=False),
        sa.Column('reason', sa.String(length=48), nullable=False),
        sa.Column('status', sa.String(length=24), server_default='pending', nullable=False),
        sa.Column('attempt_count', sa.Integer(), server_default='0', nullable=False),
        sa.Column('next_retry_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('error_message', sa.String(length=500), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('completed_at', sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('ix_github_blob_cleanup_due', 'github_blob_cleanup_tasks', ['status', 'next_retry_at', 'created_at'], unique=False)
    op.create_index('ix_github_blob_cleanup_storage_key', 'github_blob_cleanup_tasks', ['storage_key'], unique=False)

    op.add_column('github_repositories', sa.Column('active_sync_id', sa.UUID(), nullable=True))
    op.create_index(op.f('ix_github_repositories_active_sync_id'), 'github_repositories', ['active_sync_id'], unique=False)
    op.create_unique_constraint('uq_github_repos_id_owner', 'github_repositories', ['id', 'owner_id'])

    op.add_column('github_repository_syncs', sa.Column('files_retrieved', sa.Integer(), server_default='0', nullable=False))
    op.add_column('github_repository_syncs', sa.Column('files_skipped', sa.Integer(), server_default='0', nullable=False))
    op.add_column('github_repository_syncs', sa.Column('files_failed', sa.Integer(), server_default='0', nullable=False))
    op.add_column('github_repository_syncs', sa.Column('files_quarantined', sa.Integer(), server_default='0', nullable=False))
    op.add_column('github_repository_syncs', sa.Column('secrets_redacted_total', sa.Integer(), server_default='0', nullable=False))
    op.add_column('github_repository_syncs', sa.Column('sanitized_bytes_persisted', sa.BigInteger(), server_default='0', nullable=False))
    op.create_index('uq_github_repo_staging_sync', 'github_repository_syncs', ['repository_id'], unique=True, postgresql_where=sa.text("status = 'staging'"))
    op.create_unique_constraint('uq_github_repo_syncs_id_repo', 'github_repository_syncs', ['id', 'repository_id'])
    op.create_unique_constraint('uq_github_repo_syncs_id_repo_owner', 'github_repository_syncs', ['id', 'repository_id', 'owner_id'])
    op.create_foreign_key('fk_github_repo_syncs_repo_owner', 'github_repository_syncs', 'github_repositories', ['repository_id', 'owner_id'], ['id', 'owner_id'], ondelete='CASCADE')

    op.create_foreign_key('fk_github_repos_active_sync_same_repo', 'github_repositories', 'github_repository_syncs', ['active_sync_id', 'id'], ['id', 'repository_id'], ondelete='NO ACTION')

    op.create_table(
        'github_repository_files',
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('sync_id', sa.UUID(), nullable=False),
        sa.Column('repository_id', sa.UUID(), nullable=False),
        sa.Column('owner_id', sa.UUID(), nullable=False),
        sa.Column('commit_sha', sa.String(length=64), nullable=False),
        sa.Column('path', sa.String(length=1024), nullable=False),
        sa.Column('git_mode', sa.String(length=16), nullable=False),
        sa.Column('blob_sha', sa.String(length=64), nullable=True),
        sa.Column('size_bytes', sa.BigInteger(), server_default='0', nullable=False),
        sa.Column('sanitized_size_bytes', sa.BigInteger(), nullable=True),
        sa.Column('is_binary', sa.Boolean(), server_default='false', nullable=False),
        sa.Column('is_symlink', sa.Boolean(), server_default='false', nullable=False),
        sa.Column('is_submodule', sa.Boolean(), server_default='false', nullable=False),
        sa.Column('encoding', sa.String(length=32), nullable=True),
        sa.Column('retrieval_status', sa.String(length=32), server_default='pending', nullable=False),
        sa.Column('redaction_status', sa.String(length=32), server_default='not_applicable', nullable=False),
        sa.Column('skip_reason', sa.String(length=64), nullable=True),
        sa.Column('sanitized_storage_key', sa.String(length=512), nullable=True),
        sa.Column('sanitized_sha256', sa.String(length=64), nullable=True),
        sa.Column('redactions_count', sa.Integer(), server_default='0', nullable=False),
        sa.Column('redaction_findings', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column('error_code', sa.String(length=64), nullable=True),
        sa.Column('error_message', sa.String(length=500), nullable=True),
        sa.Column('processed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['owner_id'], ['users.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['sync_id', 'repository_id', 'owner_id'], ['github_repository_syncs.id', 'github_repository_syncs.repository_id', 'github_repository_syncs.owner_id'], name='fk_github_repo_files_sync_repo_owner', ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('sync_id', 'path', name='uq_github_repo_files_sync_path'),
    )
    op.create_index('ix_github_repo_files_owner_repo', 'github_repository_files', ['owner_id', 'repository_id'], unique=False)
    op.create_index('ix_github_repo_files_repo_sync', 'github_repository_files', ['repository_id', 'sync_id'], unique=False)
    op.create_index('ix_github_repo_files_storage_key', 'github_repository_files', ['sanitized_storage_key'], unique=False)
    op.create_index('ix_github_repo_files_sync_status', 'github_repository_files', ['sync_id', 'retrieval_status'], unique=False)


def downgrade() -> None:
    op.drop_index('ix_github_repo_files_sync_status', table_name='github_repository_files')
    op.drop_index('ix_github_repo_files_storage_key', table_name='github_repository_files')
    op.drop_index('ix_github_repo_files_repo_sync', table_name='github_repository_files')
    op.drop_index('ix_github_repo_files_owner_repo', table_name='github_repository_files')
    op.drop_table('github_repository_files')

    op.drop_constraint('fk_github_repos_active_sync_same_repo', 'github_repositories', type_='foreignkey')

    op.drop_constraint('fk_github_repo_syncs_repo_owner', 'github_repository_syncs', type_='foreignkey')
    op.drop_constraint('uq_github_repo_syncs_id_repo_owner', 'github_repository_syncs', type_='unique')
    op.drop_constraint('uq_github_repo_syncs_id_repo', 'github_repository_syncs', type_='unique')
    op.drop_index('uq_github_repo_staging_sync', table_name='github_repository_syncs', postgresql_where=sa.text("status = 'staging'"))
    op.drop_column('github_repository_syncs', 'sanitized_bytes_persisted')
    op.drop_column('github_repository_syncs', 'secrets_redacted_total')
    op.drop_column('github_repository_syncs', 'files_quarantined')
    op.drop_column('github_repository_syncs', 'files_failed')
    op.drop_column('github_repository_syncs', 'files_skipped')
    op.drop_column('github_repository_syncs', 'files_retrieved')

    op.drop_constraint('uq_github_repos_id_owner', 'github_repositories', type_='unique')
    op.drop_index(op.f('ix_github_repositories_active_sync_id'), table_name='github_repositories')
    op.drop_column('github_repositories', 'active_sync_id')

    op.drop_index('ix_github_blob_cleanup_storage_key', table_name='github_blob_cleanup_tasks')
    op.drop_index('ix_github_blob_cleanup_due', table_name='github_blob_cleanup_tasks')
    op.drop_table('github_blob_cleanup_tasks')
