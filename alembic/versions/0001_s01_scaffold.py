import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0001_s01_scaffold"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "demo_documents",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("source_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("slug", sa.Text(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("content_hash", sa.Text(), nullable=False),
        sa.Column(
            "metadata",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("corpus_revision", sa.Text(), nullable=False),
        sa.Column("synthetic", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("origin", sa.Text(), nullable=False, server_default=sa.text("'synthetic'")),
        sa.PrimaryKeyConstraint("id", name="pk_demo_documents"),
        sa.UniqueConstraint("source_id", "revision", name="uq_demo_documents_source_revision"),
        sa.UniqueConstraint("slug", "revision", name="uq_demo_documents_slug_revision"),
        sa.CheckConstraint(
            "kind IN ('vacancy', 'resume', 'project', 'course', 'note')",
            name="ck_demo_documents_kind",
        ),
        sa.CheckConstraint("revision >= 1", name="ck_demo_documents_revision"),
        sa.CheckConstraint("length(content_hash) = 64", name="ck_demo_documents_content_hash_len"),
        sa.CheckConstraint(
            "jsonb_typeof(metadata) = 'object'",
            name="ck_demo_documents_metadata_object",
        ),
        sa.CheckConstraint("synthetic", name="ck_demo_documents_synthetic"),
        sa.CheckConstraint("origin = 'synthetic'", name="ck_demo_documents_origin"),
    )
    op.create_index("ix_demo_documents_kind", "demo_documents", ["kind"])
    op.create_index("ix_demo_documents_source_id", "demo_documents", ["source_id"])
    op.execute(
        """
        CREATE OR REPLACE FUNCTION demo_documents_immutable() RETURNS trigger AS $$
        BEGIN
            RAISE EXCEPTION 'demo_documents rows are immutable';
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_demo_documents_immutable
        BEFORE UPDATE OR DELETE ON demo_documents
        FOR EACH ROW EXECUTE FUNCTION demo_documents_immutable();
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_demo_documents_immutable ON demo_documents")
    op.execute("DROP FUNCTION IF EXISTS demo_documents_immutable()")
    op.drop_index("ix_demo_documents_source_id", table_name="demo_documents")
    op.drop_index("ix_demo_documents_kind", table_name="demo_documents")
    op.drop_table("demo_documents")
