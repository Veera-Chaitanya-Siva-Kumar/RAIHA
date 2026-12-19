"""add_report_documents_table

Revision ID: c4e7f2a1d890
Revises: b2f1c8d4e9a0
Create Date: 2026-12-12 19:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = 'c4e7f2a1d890'
down_revision: Union[str, Sequence[str], None] = 'b2f1c8d4e9a0'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'report_documents',
        sa.Column('id', sa.UUID(), nullable=False),
        sa.Column('report_id', sa.UUID(), nullable=False),
        sa.Column('document_id', sa.UUID(), nullable=True),
        sa.Column('document_name', sa.String(length=255), nullable=False),
        sa.Column('position', sa.Integer(), server_default='0', nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['document_id'], ['documents.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['report_id'], ['reports.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('report_id', 'document_id', name='uq_report_documents_report_doc'),
    )
    op.create_index('ix_report_documents_report_id', 'report_documents', ['report_id'], unique=False)
    op.create_index('ix_report_documents_document_id', 'report_documents', ['document_id'], unique=False)
    op.create_index('ix_report_documents_report_pos', 'report_documents', ['report_id', 'position'], unique=False)

    # Backfill existing single-document report associations safely
    op.execute(
        """
        INSERT INTO report_documents (id, report_id, document_id, document_name, position, created_at)
        SELECT
            gen_random_uuid(),
            r.id,
            r.document_id,
            COALESCE(d.original_filename, 'Document'),
            0,
            r.created_at
        FROM reports r
        LEFT JOIN documents d ON d.id = r.document_id
        WHERE r.document_id IS NOT NULL
        """
    )


def downgrade() -> None:
    op.drop_index('ix_report_documents_report_pos', table_name='report_documents')
    op.drop_index('ix_report_documents_document_id', table_name='report_documents')
    op.drop_index('ix_report_documents_report_id', table_name='report_documents')
    op.drop_table('report_documents')
