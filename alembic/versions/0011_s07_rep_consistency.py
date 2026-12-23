from collections.abc import Sequence

from alembic import op

revision = "0011_s07_rep_consistency"
down_revision = "0010_s07_hardening"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None

FUNCTION_SQL = """
CREATE OR REPLACE FUNCTION career_report_representative_consistency() RETURNS trigger AS $$
DECLARE
    target_document_id uuid;
BEGIN
    IF TG_TABLE_NAME = 'career_report_documents' THEN
        IF TG_OP = 'DELETE' THEN
            target_document_id := OLD.id;
        ELSE
            target_document_id := NEW.id;
        END IF;
    ELSE
        IF TG_OP = 'DELETE' THEN
            target_document_id := OLD.document_id;
        ELSE
            target_document_id := NEW.document_id;
        END IF;
    END IF;
    IF EXISTS (
        SELECT 1 FROM career_report_documents d
        WHERE d.id = target_document_id AND NOT d.evidence_lost
    ) THEN
        IF (
            SELECT count(*) FROM career_report_versions v
            WHERE v.document_id = target_document_id
              AND v.representative
              AND NOT v.evidence_lost
        ) <> 1 THEN
            RAISE EXCEPTION 'live career report document requires one live representative';
        END IF;
        IF NOT EXISTS (
            SELECT 1
            FROM career_report_documents d
            JOIN career_report_versions v
              ON v.document_id = d.id
             AND v.report_id = d.report_id
             AND v.workspace_id = d.workspace_id
            WHERE d.id = target_document_id
              AND NOT d.evidence_lost
              AND v.representative
              AND NOT v.evidence_lost
              AND v.source_id = d.representative_source_id
              AND v.source_version_id = d.representative_version_id
              AND v.revision = d.representative_revision
              AND v.content_hash = d.content_hash
        ) THEN
            RAISE EXCEPTION 'representative version must match document';
        END IF;
    ELSE
        IF EXISTS (
            SELECT 1 FROM career_report_versions v
            WHERE v.document_id = target_document_id
              AND v.representative
              AND NOT v.evidence_lost
        ) THEN
            RAISE EXCEPTION 'lost career report document cannot keep a live representative version';
        END IF;
    END IF;
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;
"""


VALIDATE_EXISTING_SQL = """
DO $$
DECLARE
    bad integer;
BEGIN
    SELECT count(*) INTO bad
    FROM career_report_documents d
    WHERE NOT d.evidence_lost
      AND (
          (
              SELECT count(*) FROM career_report_versions v
              WHERE v.document_id = d.id
                AND v.representative
                AND NOT v.evidence_lost
          ) <> 1
          OR NOT EXISTS (
              SELECT 1 FROM career_report_versions v
              WHERE v.document_id = d.id
                AND v.report_id = d.report_id
                AND v.workspace_id = d.workspace_id
                AND v.representative
                AND NOT v.evidence_lost
                AND v.source_id = d.representative_source_id
                AND v.source_version_id = d.representative_version_id
                AND v.revision = d.representative_revision
                AND v.content_hash = d.content_hash
          )
      );
    IF bad > 0 THEN
        RAISE EXCEPTION 'existing live career report documents have inconsistent representatives';
    END IF;
    SELECT count(*) INTO bad
    FROM career_report_documents d
    WHERE d.evidence_lost
      AND EXISTS (
          SELECT 1 FROM career_report_versions v
          WHERE v.document_id = d.id
            AND v.representative
            AND NOT v.evidence_lost
      );
    IF bad > 0 THEN
        RAISE EXCEPTION 'existing lost career report documents have live representatives';
    END IF;
END;
$$;
"""


def upgrade() -> None:
    op.execute("LOCK TABLE career_report_documents IN ACCESS EXCLUSIVE MODE")
    op.execute("LOCK TABLE career_report_versions IN ACCESS EXCLUSIVE MODE")
    op.execute(VALIDATE_EXISTING_SQL)
    op.execute(FUNCTION_SQL)
    op.execute(
        """
        CREATE CONSTRAINT TRIGGER career_report_documents_representative_consistency
        AFTER INSERT OR UPDATE OR DELETE ON career_report_documents
        DEFERRABLE INITIALLY DEFERRED
        FOR EACH ROW EXECUTE FUNCTION career_report_representative_consistency();
        """
    )
    op.execute(
        """
        CREATE CONSTRAINT TRIGGER career_report_versions_representative_consistency
        AFTER INSERT OR UPDATE OR DELETE ON career_report_versions
        DEFERRABLE INITIALLY DEFERRED
        FOR EACH ROW EXECUTE FUNCTION career_report_representative_consistency();
        """
    )


def downgrade() -> None:
    op.execute(
        "DROP TRIGGER IF EXISTS career_report_documents_representative_consistency "
        "ON career_report_documents"
    )
    op.execute(
        "DROP TRIGGER IF EXISTS career_report_versions_representative_consistency "
        "ON career_report_versions"
    )
    op.execute("DROP FUNCTION IF EXISTS career_report_representative_consistency()")
