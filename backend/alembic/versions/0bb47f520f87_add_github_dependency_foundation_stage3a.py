"""add_github_dependency_foundation_stage3a

Revision ID: 0bb47f520f87
Revises: 11324a449dd7
Create Date: 2026-12-11 21:55:44.836181

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = '0bb47f520f87'
down_revision: Union[str, Sequence[str], None] = '11324a449dd7'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'github_repository_dependency_runs',
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('sync_id', sa.UUID(), nullable=False),
        sa.Column('repository_id', sa.UUID(), nullable=False),
        sa.Column('owner_id', sa.UUID(), nullable=False),
        sa.Column('commit_sha', sa.String(length=64), nullable=False),
        sa.Column('analyzer_version', sa.String(length=32), nullable=False),
        sa.Column('status', sa.String(length=32), server_default='staging', nullable=False),
        sa.Column('is_active', sa.Boolean(), server_default='false', nullable=False),
        sa.Column('error_code', sa.String(length=64), nullable=True),
        sa.Column('error_message', sa.String(length=500), nullable=True),
        sa.Column('started_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('completed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('manifests_discovered_count', sa.Integer(), server_default='0', nullable=False),
        sa.Column('manifests_parsed_count', sa.Integer(), server_default='0', nullable=False),
        sa.Column('lockfiles_parsed_count', sa.Integer(), server_default='0', nullable=False),
        sa.Column('total_dependencies_count', sa.Integer(), server_default='0', nullable=False),
        sa.Column('direct_dependencies_count', sa.Integer(), server_default='0', nullable=False),
        sa.Column('transitive_dependencies_count', sa.Integer(), server_default='0', nullable=False),
        sa.Column('unknown_depth_dependencies_count', sa.Integer(), server_default='0', nullable=False),
        sa.Column('runtime_dependencies_count', sa.Integer(), server_default='0', nullable=False),
        sa.Column('dev_dependencies_count', sa.Integer(), server_default='0', nullable=False),
        sa.Column('resolved_dependencies_count', sa.Integer(), server_default='0', nullable=False),
        sa.Column('unresolved_dependencies_count', sa.Integer(), server_default='0', nullable=False),
        sa.Column('edges_count', sa.Integer(), server_default='0', nullable=False),
        sa.Column('has_lockfile_coverage', sa.Boolean(), server_default='false', nullable=False),
        sa.Column('ecosystems_detected', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column('partial_reasons', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.ForeignKeyConstraint(['owner_id'], ['users.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(
            ['sync_id', 'repository_id', 'owner_id'],
            [
                'github_repository_syncs.id',
                'github_repository_syncs.repository_id',
                'github_repository_syncs.owner_id',
            ],
            name='fk_gh_dep_runs_sync_repo_owner',
            ondelete='CASCADE',
        ),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint(
            'id',
            'sync_id',
            'repository_id',
            'owner_id',
            name='uq_gh_dep_runs_id_sync_repo_owner',
        ),
    )
    op.create_index(
        'uq_gh_dep_active_per_sync',
        'github_repository_dependency_runs',
        ['sync_id'],
        unique=True,
        postgresql_where=sa.text('is_active = true'),
    )
    op.create_index(
        'uq_gh_dep_staging_per_sync',
        'github_repository_dependency_runs',
        ['sync_id'],
        unique=True,
        postgresql_where=sa.text("status = 'staging'"),
    )
    op.create_index(
        'ix_gh_dep_runs_sync_created',
        'github_repository_dependency_runs',
        ['sync_id', 'created_at'],
        unique=False,
    )
    op.create_index(
        'ix_gh_dep_runs_repo_owner',
        'github_repository_dependency_runs',
        ['repository_id', 'owner_id'],
        unique=False,
    )

    op.create_table(
        'github_repository_dependencies',
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('dependency_run_id', sa.UUID(), nullable=False),
        sa.Column('sync_id', sa.UUID(), nullable=False),
        sa.Column('repository_id', sa.UUID(), nullable=False),
        sa.Column('owner_id', sa.UUID(), nullable=False),
        sa.Column('manifest_file_id', sa.UUID(), nullable=True),
        sa.Column('lockfile_file_id', sa.UUID(), nullable=True),
        sa.Column('ecosystem', sa.String(length=32), nullable=False),
        sa.Column('package_name', sa.String(length=255), nullable=False),
        sa.Column('normalized_name', sa.String(length=255), nullable=False),
        sa.Column('declared_requirement', sa.String(length=255), nullable=True),
        sa.Column('resolved_version', sa.String(length=128), nullable=True),
        sa.Column('version_source', sa.String(length=32), nullable=False),
        sa.Column('dependency_depth', sa.String(length=16), server_default='unknown', nullable=False),
        sa.Column('dependency_scope', sa.String(length=16), server_default='unknown', nullable=False),
        sa.Column('relationship_source', sa.String(length=32), server_default='unavailable', nullable=False),
        sa.Column('manifest_path', sa.String(length=1024), nullable=True),
        sa.Column('lockfile_path', sa.String(length=1024), nullable=True),
        sa.Column('dependency_key', sa.String(length=512), nullable=False),
        sa.Column('extra_metadata', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint(
            'manifest_file_id IS NOT NULL OR lockfile_file_id IS NOT NULL',
            name='ck_gh_deps_has_source_file',
        ),
        sa.ForeignKeyConstraint(['owner_id'], ['users.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(
            ['dependency_run_id', 'sync_id', 'repository_id', 'owner_id'],
            [
                'github_repository_dependency_runs.id',
                'github_repository_dependency_runs.sync_id',
                'github_repository_dependency_runs.repository_id',
                'github_repository_dependency_runs.owner_id',
            ],
            name='fk_gh_deps_run_sync_repo_owner',
            ondelete='CASCADE',
        ),
        sa.ForeignKeyConstraint(
            ['manifest_file_id', 'sync_id', 'repository_id', 'owner_id'],
            [
                'github_repository_files.id',
                'github_repository_files.sync_id',
                'github_repository_files.repository_id',
                'github_repository_files.owner_id',
            ],
            name='fk_gh_deps_manifest_file_sync_repo_owner',
            ondelete='CASCADE',
        ),
        sa.ForeignKeyConstraint(
            ['lockfile_file_id', 'sync_id', 'repository_id', 'owner_id'],
            [
                'github_repository_files.id',
                'github_repository_files.sync_id',
                'github_repository_files.repository_id',
                'github_repository_files.owner_id',
            ],
            name='fk_gh_deps_lockfile_file_sync_repo_owner',
            ondelete='CASCADE',
        ),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint(
            'id',
            'dependency_run_id',
            'sync_id',
            'repository_id',
            'owner_id',
            name='uq_gh_deps_id_run_sync_repo_owner',
        ),
        sa.UniqueConstraint(
            'dependency_run_id',
            'dependency_key',
            name='uq_gh_deps_run_key',
        ),
    )
    op.create_index(
        'ix_gh_deps_run_ecosystem',
        'github_repository_dependencies',
        ['dependency_run_id', 'ecosystem'],
        unique=False,
    )
    op.create_index(
        'ix_gh_deps_run_depth_scope',
        'github_repository_dependencies',
        ['dependency_run_id', 'dependency_depth', 'dependency_scope'],
        unique=False,
    )
    op.create_index(
        'ix_gh_deps_run_norm_name',
        'github_repository_dependencies',
        ['dependency_run_id', 'normalized_name'],
        unique=False,
    )
    op.create_index(
        'ix_gh_deps_owner_repo',
        'github_repository_dependencies',
        ['owner_id', 'repository_id'],
        unique=False,
    )

    op.create_table(
        'github_repository_dependency_edges',
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('dependency_run_id', sa.UUID(), nullable=False),
        sa.Column('sync_id', sa.UUID(), nullable=False),
        sa.Column('repository_id', sa.UUID(), nullable=False),
        sa.Column('owner_id', sa.UUID(), nullable=False),
        sa.Column('parent_dependency_id', sa.UUID(), nullable=False),
        sa.Column('child_dependency_id', sa.UUID(), nullable=False),
        sa.Column('relationship_type', sa.String(length=24), server_default='requires', nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint(
            'parent_dependency_id <> child_dependency_id',
            name='ck_gh_dep_edges_no_self_loop',
        ),
        sa.ForeignKeyConstraint(['owner_id'], ['users.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(
            ['dependency_run_id', 'sync_id', 'repository_id', 'owner_id'],
            [
                'github_repository_dependency_runs.id',
                'github_repository_dependency_runs.sync_id',
                'github_repository_dependency_runs.repository_id',
                'github_repository_dependency_runs.owner_id',
            ],
            name='fk_gh_dep_edges_run_sync_repo_owner',
            ondelete='CASCADE',
        ),
        sa.ForeignKeyConstraint(
            ['parent_dependency_id', 'dependency_run_id', 'sync_id', 'repository_id', 'owner_id'],
            [
                'github_repository_dependencies.id',
                'github_repository_dependencies.dependency_run_id',
                'github_repository_dependencies.sync_id',
                'github_repository_dependencies.repository_id',
                'github_repository_dependencies.owner_id',
            ],
            name='fk_gh_dep_edges_parent_run_sync_repo_owner',
            ondelete='CASCADE',
        ),
        sa.ForeignKeyConstraint(
            ['child_dependency_id', 'dependency_run_id', 'sync_id', 'repository_id', 'owner_id'],
            [
                'github_repository_dependencies.id',
                'github_repository_dependencies.dependency_run_id',
                'github_repository_dependencies.sync_id',
                'github_repository_dependencies.repository_id',
                'github_repository_dependencies.owner_id',
            ],
            name='fk_gh_dep_edges_child_run_sync_repo_owner',
            ondelete='CASCADE',
        ),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint(
            'dependency_run_id',
            'parent_dependency_id',
            'child_dependency_id',
            'relationship_type',
            name='uq_gh_dep_edges_run_parent_child_type',
        ),
    )
    op.create_index(
        'ix_gh_dep_edges_run_parent',
        'github_repository_dependency_edges',
        ['dependency_run_id', 'parent_dependency_id'],
        unique=False,
    )
    op.create_index(
        'ix_gh_dep_edges_run_child',
        'github_repository_dependency_edges',
        ['dependency_run_id', 'child_dependency_id'],
        unique=False,
    )
    op.create_index(
        'ix_gh_dep_edges_owner_repo',
        'github_repository_dependency_edges',
        ['owner_id', 'repository_id'],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index('ix_gh_dep_edges_owner_repo', table_name='github_repository_dependency_edges')
    op.drop_index('ix_gh_dep_edges_run_child', table_name='github_repository_dependency_edges')
    op.drop_index('ix_gh_dep_edges_run_parent', table_name='github_repository_dependency_edges')
    op.drop_table('github_repository_dependency_edges')

    op.drop_index('ix_gh_deps_owner_repo', table_name='github_repository_dependencies')
    op.drop_index('ix_gh_deps_run_norm_name', table_name='github_repository_dependencies')
    op.drop_index('ix_gh_deps_run_depth_scope', table_name='github_repository_dependencies')
    op.drop_index('ix_gh_deps_run_ecosystem', table_name='github_repository_dependencies')
    op.drop_table('github_repository_dependencies')

    op.drop_index('ix_gh_dep_runs_repo_owner', table_name='github_repository_dependency_runs')
    op.drop_index('ix_gh_dep_runs_sync_created', table_name='github_repository_dependency_runs')
    op.drop_index('uq_gh_dep_staging_per_sync', table_name='github_repository_dependency_runs', postgresql_where=sa.text("status = 'staging'"))
    op.drop_index('uq_gh_dep_active_per_sync', table_name='github_repository_dependency_runs', postgresql_where=sa.text('is_active = true'))
    op.drop_table('github_repository_dependency_runs')
