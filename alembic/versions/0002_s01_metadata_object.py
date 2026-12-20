from alembic import op

revision = "0002_s01_metadata_object"
down_revision = "0001_s01_scaffold"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        DO $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1
                FROM pg_constraint
                WHERE conname = 'ck_demo_documents_metadata_object'
                  AND conrelid = 'demo_documents'::regclass
            ) THEN
                ALTER TABLE demo_documents
                ADD CONSTRAINT ck_demo_documents_metadata_object
                CHECK (jsonb_typeof(metadata) = 'object');
            END IF;
        END;
        $$;
        """
    )


def downgrade() -> None:
    op.execute(
        "ALTER TABLE demo_documents DROP CONSTRAINT IF EXISTS ck_demo_documents_metadata_object"
    )
