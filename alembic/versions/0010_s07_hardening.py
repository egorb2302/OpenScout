from collections.abc import Sequence

from alembic import op

revision = "0010_s07_hardening"
down_revision = "0009_s07_hardening"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None

OLD_DOCUMENT_GUARD = """
CREATE OR REPLACE FUNCTION career_report_documents_guard() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NEW.evidence_lost THEN
            RAISE EXCEPTION 'career_report_documents must be inserted live';
        END IF;
        RETURN NEW;
    END IF;
    IF OLD.evidence_lost THEN
        RAISE EXCEPTION 'lost career_report_documents cannot be altered';
    END IF;
    IF NEW.evidence_lost THEN
        IF NEW.evidence_lost_at IS NOT NULL
           AND NEW.extraction_status = 'evidence_lost'
           AND NEW.content_hash IS NULL
           AND NEW.unrecognized_reason IS NULL
           AND NEW.role IS NULL AND NEW.employer IS NULL
           AND NEW.work_mode IS NULL AND NEW.language IS NULL
           AND NEW.posted_at IS NULL AND NEW.salary_min IS NULL
           AND NEW.salary_max IS NULL AND NEW.salary_currency IS NULL
           AND NEW.role_source IS NULL AND NEW.employer_source IS NULL
           AND NEW.work_mode_source IS NULL AND NEW.language_source IS NULL
           AND NEW.posted_at_source IS NULL AND NEW.salary_source IS NULL
           AND NEW.id = OLD.id AND NEW.report_id = OLD.report_id
           AND NEW.workspace_id = OLD.workspace_id
           AND NEW.representative_source_id = OLD.representative_source_id
           AND NEW.representative_version_id = OLD.representative_version_id
           AND NEW.representative_revision = OLD.representative_revision
           AND NEW.requirement_lines_total = OLD.requirement_lines_total
           AND NEW.requirement_lines_recognized = OLD.requirement_lines_recognized
           AND NEW.created_at = OLD.created_at
           AND NEW.updated_at >= OLD.updated_at THEN
            RETURN NEW;
        END IF;
        RAISE EXCEPTION 'career_report_documents loss transition must scrub fields';
    END IF;
    IF NEW.id = OLD.id AND NEW.report_id = OLD.report_id
       AND NEW.workspace_id = OLD.workspace_id
       AND NEW.content_hash = OLD.content_hash
       AND NEW.extraction_status = OLD.extraction_status
       AND NEW.unrecognized_reason IS NOT DISTINCT FROM OLD.unrecognized_reason
       AND NEW.requirement_lines_total = OLD.requirement_lines_total
       AND NEW.requirement_lines_recognized = OLD.requirement_lines_recognized
       AND NEW.evidence_lost = false
       AND NEW.evidence_lost_at IS NULL
       AND NEW.created_at = OLD.created_at
       AND NEW.updated_at >= OLD.updated_at
       AND (NEW.representative_source_id <> OLD.representative_source_id
            OR NEW.representative_version_id <> OLD.representative_version_id
            OR NEW.representative_revision <> OLD.representative_revision)
       AND EXISTS (
           SELECT 1 FROM career_report_versions v
           WHERE v.document_id = NEW.id
             AND v.report_id = NEW.report_id
             AND v.workspace_id = NEW.workspace_id
             AND v.source_id = NEW.representative_source_id
             AND v.source_version_id = NEW.representative_version_id
             AND v.revision = NEW.representative_revision
             AND v.content_hash = NEW.content_hash
             AND NOT v.evidence_lost
       ) THEN
        RETURN NEW;
    END IF;
    RAISE EXCEPTION 'career_report_documents are immutable except promotion or loss';
END;
$$ LANGUAGE plpgsql;
"""

HARDENED_DOCUMENT_GUARD = """
CREATE OR REPLACE FUNCTION career_report_documents_guard() RETURNS trigger AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        IF NEW.evidence_lost THEN
            RAISE EXCEPTION 'career_report_documents must be inserted live';
        END IF;
        RETURN NEW;
    END IF;
    IF OLD.evidence_lost THEN
        RAISE EXCEPTION 'lost career_report_documents cannot be altered';
    END IF;
    IF NEW.evidence_lost THEN
        IF NEW.evidence_lost_at IS NOT NULL
           AND NEW.extraction_status = 'evidence_lost'
           AND NEW.content_hash IS NULL
           AND NEW.unrecognized_reason IS NULL
           AND NEW.role IS NULL AND NEW.employer IS NULL
           AND NEW.work_mode IS NULL AND NEW.language IS NULL
           AND NEW.posted_at IS NULL AND NEW.salary_min IS NULL
           AND NEW.salary_max IS NULL AND NEW.salary_currency IS NULL
           AND NEW.role_source IS NULL AND NEW.employer_source IS NULL
           AND NEW.work_mode_source IS NULL AND NEW.language_source IS NULL
           AND NEW.posted_at_source IS NULL AND NEW.salary_source IS NULL
           AND NEW.id = OLD.id AND NEW.report_id = OLD.report_id
           AND NEW.workspace_id = OLD.workspace_id
           AND NEW.representative_source_id = OLD.representative_source_id
           AND NEW.representative_version_id = OLD.representative_version_id
           AND NEW.representative_revision = OLD.representative_revision
           AND NEW.requirement_lines_total = OLD.requirement_lines_total
           AND NEW.requirement_lines_recognized = OLD.requirement_lines_recognized
           AND NEW.created_at = OLD.created_at
           AND NEW.updated_at >= OLD.updated_at THEN
            RETURN NEW;
        END IF;
        RAISE EXCEPTION 'career_report_documents loss transition must scrub fields';
    END IF;
    IF NEW.id = OLD.id AND NEW.report_id = OLD.report_id
       AND NEW.workspace_id = OLD.workspace_id
       AND NEW.content_hash = OLD.content_hash
       AND NEW.extraction_status = OLD.extraction_status
       AND NEW.unrecognized_reason IS NOT DISTINCT FROM OLD.unrecognized_reason
       AND NEW.requirement_lines_total = OLD.requirement_lines_total
       AND NEW.requirement_lines_recognized = OLD.requirement_lines_recognized
       AND NEW.evidence_lost = false
       AND NEW.evidence_lost_at IS NULL
       AND NEW.created_at = OLD.created_at
       AND NEW.updated_at >= OLD.updated_at
       AND (NEW.representative_source_id <> OLD.representative_source_id
            OR NEW.representative_version_id <> OLD.representative_version_id
            OR NEW.representative_revision <> OLD.representative_revision)
       AND EXISTS (
           SELECT 1 FROM career_report_versions oldv
           WHERE oldv.document_id = OLD.id
             AND oldv.report_id = OLD.report_id
             AND oldv.workspace_id = OLD.workspace_id
             AND oldv.source_id = OLD.representative_source_id
             AND oldv.source_version_id = OLD.representative_version_id
             AND oldv.revision = OLD.representative_revision
             AND oldv.evidence_lost
       )
       AND EXISTS (
           SELECT 1 FROM career_report_versions v
           WHERE v.document_id = NEW.id
             AND v.report_id = NEW.report_id
             AND v.workspace_id = NEW.workspace_id
             AND v.source_id = NEW.representative_source_id
             AND v.source_version_id = NEW.representative_version_id
             AND v.revision = NEW.representative_revision
             AND v.content_hash = NEW.content_hash
             AND NOT v.evidence_lost
             AND NOT EXISTS (
                 SELECT 1 FROM career_report_versions earlier
                 WHERE earlier.document_id = v.document_id
                   AND earlier.report_id = v.report_id
                   AND earlier.workspace_id = v.workspace_id
                   AND NOT earlier.evidence_lost
                   AND (
                       earlier.source_created_at < v.source_created_at
                       OR (earlier.source_created_at = v.source_created_at
                           AND earlier.source_id < v.source_id)
                       OR (earlier.source_created_at = v.source_created_at
                           AND earlier.source_id = v.source_id
                           AND earlier.source_version_id < v.source_version_id)
                   )
             )
       ) THEN
        RETURN NEW;
    END IF;
    RAISE EXCEPTION 'career_report_documents are immutable except promotion or loss';
END;
$$ LANGUAGE plpgsql;
"""


def _replace_guard(sql: str) -> None:
    op.execute("LOCK TABLE career_report_documents IN ACCESS EXCLUSIVE MODE")
    op.execute(sql)
    op.execute("DROP TRIGGER IF EXISTS career_report_documents_guard ON career_report_documents")
    op.execute(
        """
        CREATE TRIGGER career_report_documents_guard
        BEFORE INSERT OR UPDATE ON career_report_documents
        FOR EACH ROW EXECUTE FUNCTION career_report_documents_guard();
        """
    )


def upgrade() -> None:
    _replace_guard(HARDENED_DOCUMENT_GUARD)


def downgrade() -> None:
    _replace_guard(OLD_DOCUMENT_GUARD)
