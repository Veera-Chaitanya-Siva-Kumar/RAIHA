"""add_github_classification_stage2c

Revision ID: 11324a449dd7
Revises: 64ec06268bce
Create Date: 2026-12-11 19:23:41.364653

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = '11324a449dd7'
down_revision: Union[str, Sequence[str], None] = '64ec06268bce'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_unique_constraint(
        'uq_github_repo_files_id_sync_repo_owner',
        'github_repository_files',
        ['id', 'sync_id', 'repository_id', 'owner_id'],
    )

    op.create_table(
        'github_repository_classification_runs',
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('sync_id', sa.UUID(), nullable=False),
        sa.Column('repository_id', sa.UUID(), nullable=False),
        sa.Column('owner_id', sa.UUID(), nullable=False),
        sa.Column('commit_sha', sa.String(length=64), nullable=False),
        sa.Column('classifier_version', sa.String(length=32), nullable=False),
        sa.Column('status', sa.String(length=32), server_default='staging', nullable=False),
        sa.Column('is_active', sa.Boolean(), server_default='false', nullable=False),
        sa.Column('error_code', sa.String(length=64), nullable=True),
        sa.Column('error_message', sa.String(length=500), nullable=True),
        sa.Column('started_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('completed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('total_files_evaluated', sa.Integer(), server_default='0', nullable=False),
        sa.Column('classified_files_count', sa.Integer(), server_default='0', nullable=False),
        sa.Column('metadata_only_files_count', sa.Integer(), server_default='0', nullable=False),
        sa.Column('deliberately_skipped_count', sa.Integer(), server_default='0', nullable=False),
        sa.Column('blocked_or_quarantined_count', sa.Integer(), server_default='0', nullable=False),
        sa.Column('failed_or_unclassified_count', sa.Integer(), server_default='0', nullable=False),
        sa.Column('ambiguous_files_count', sa.Integer(), server_default='0', nullable=False),
        sa.Column('source_files_count', sa.Integer(), server_default='0', nullable=False),
        sa.Column('test_files_count', sa.Integer(), server_default='0', nullable=False),
        sa.Column('config_files_count', sa.Integer(), server_default='0', nullable=False),
        sa.Column('infra_files_count', sa.Integer(), server_default='0', nullable=False),
        sa.Column('doc_files_count', sa.Integer(), server_default='0', nullable=False),
        sa.Column('build_files_count', sa.Integer(), server_default='0', nullable=False),
        sa.Column('manifest_files_count', sa.Integer(), server_default='0', nullable=False),
        sa.Column('generated_files_count', sa.Integer(), server_default='0', nullable=False),
        sa.Column('primary_language', sa.String(length=64), nullable=True),
        sa.Column('byte_metric_basis', sa.String(length=32), server_default='sanitized_utf8_bytes', nullable=False),
        sa.Column('sanitized_bytes_classified', sa.BigInteger(), server_default='0', nullable=False),
        sa.Column('language_breakdown', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column('category_breakdown', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column('detected_frameworks', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column('detected_runtimes', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column('detected_build_tools', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column('detected_ci_infra', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column('partial_reasons', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.ForeignKeyConstraint(['owner_id'], ['users.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(
            ['sync_id', 'repository_id', 'owner_id'],
            ['github_repository_syncs.id', 'github_repository_syncs.repository_id', 'github_repository_syncs.owner_id'],
            name='fk_gh_class_runs_sync_repo_owner',
            ondelete='CASCADE',
        ),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('id', 'sync_id', 'repository_id', 'owner_id', name='uq_gh_class_runs_id_sync_repo_owner'),
    )
    op.create_index('uq_gh_class_active_per_sync', 'github_repository_classification_runs', ['sync_id'], unique=True, postgresql_where=sa.text('is_active = true'))
    op.create_index('uq_gh_class_staging_per_sync', 'github_repository_classification_runs', ['sync_id'], unique=True, postgresql_where=sa.text("status = 'staging'"))
    op.create_index('ix_gh_class_runs_sync_created', 'github_repository_classification_runs', ['sync_id', 'created_at'], unique=False)
    op.create_index('ix_gh_class_runs_repo_owner', 'github_repository_classification_runs', ['repository_id', 'owner_id'], unique=False)

    op.create_table(
        'github_repository_file_classifications',
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('classification_run_id', sa.UUID(), nullable=False),
        sa.Column('file_id', sa.UUID(), nullable=False),
        sa.Column('sync_id', sa.UUID(), nullable=False),
        sa.Column('repository_id', sa.UUID(), nullable=False),
        sa.Column('owner_id', sa.UUID(), nullable=False),
        sa.Column('path', sa.String(length=1024), nullable=False),
        sa.Column('classification_status', sa.String(length=32), nullable=False),
        sa.Column('primary_language', sa.String(length=64), nullable=True),
        sa.Column('file_category', sa.String(length=32), nullable=False),
        sa.Column('is_test', sa.Boolean(), server_default='false', nullable=False),
        sa.Column('is_config', sa.Boolean(), server_default='false', nullable=False),
        sa.Column('is_infrastructure', sa.Boolean(), server_default='false', nullable=False),
        sa.Column('is_documentation', sa.Boolean(), server_default='false', nullable=False),
        sa.Column('is_build', sa.Boolean(), server_default='false', nullable=False),
        sa.Column('is_manifest', sa.Boolean(), server_default='false', nullable=False),
        sa.Column('is_generated', sa.Boolean(), server_default='false', nullable=False),
        sa.Column('detection_method', sa.String(length=32), nullable=False),
        sa.Column('confidence', sa.String(length=16), nullable=False),
        sa.Column('classifier_version', sa.String(length=32), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['owner_id'], ['users.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(
            ['classification_run_id', 'sync_id', 'repository_id', 'owner_id'],
            [
                'github_repository_classification_runs.id',
                'github_repository_classification_runs.sync_id',
                'github_repository_classification_runs.repository_id',
                'github_repository_classification_runs.owner_id',
            ],
            name='fk_gh_file_class_run_sync_repo_owner',
            ondelete='CASCADE',
        ),
        sa.ForeignKeyConstraint(
            ['file_id', 'sync_id', 'repository_id', 'owner_id'],
            [
                'github_repository_files.id',
                'github_repository_files.sync_id',
                'github_repository_files.repository_id',
                'github_repository_files.owner_id',
            ],
            name='fk_gh_file_class_file_sync_repo_owner',
            ondelete='CASCADE',
        ),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('classification_run_id', 'file_id', name='uq_gh_file_class_run_file'),
    )
    op.create_index('ix_gh_file_class_run_lang', 'github_repository_file_classifications', ['classification_run_id', 'primary_language'], unique=False)
    op.create_index('ix_gh_file_class_run_cat', 'github_repository_file_classifications', ['classification_run_id', 'file_category'], unique=False)
    op.create_index('ix_gh_file_class_owner_repo', 'github_repository_file_classifications', ['owner_id', 'repository_id'], unique=False)


def downgrade() -> None:
    op.drop_index('ix_gh_file_class_owner_repo', table_name='github_repository_file_classifications')
    op.drop_index('ix_gh_file_class_run_cat', table_name='github_repository_file_classifications')
    op.drop_index('ix_gh_file_class_run_lang', table_name='github_repository_file_classifications')
    op.drop_table('github_repository_file_classifications')

    op.drop_index('ix_gh_class_runs_repo_owner', table_name='github_repository_classification_runs')
    op.drop_index('ix_gh_class_runs_sync_created', table_name='github_repository_classification_runs')
    op.drop_index('uq_gh_class_staging_per_sync', table_name='github_repository_classification_runs', postgresql_where=sa.text("status = 'staging'"))
    op.drop_index('uq_gh_class_active_per_sync', table_name='github_repository_classification_runs', postgresql_where=sa.text('is_active = true'))
    op.drop_table('github_repository_classification_runs')

    op.drop_constraint('uq_github_repo_files_id_sync_repo_owner', 'github_repository_files', type_='unique')
