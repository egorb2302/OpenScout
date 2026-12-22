from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op
from scout.corpus.ids import DEMO_WORKSPACE_ID

revision = "0008_s07_career_matrix"
down_revision = "0007_s06_hybrid_search"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None

DEMO_WORKSPACE_ID_SQL = str(DEMO_WORKSPACE_ID)


def _create_tables() -> None:
    op.create_table(
        "career_reports",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("owner_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("operation", sa.Text(), nullable=False),
        sa.Column("dedup_key", sa.Text(), nullable=False),
        sa.Column("request_hash", sa.Text(), nullable=False),
        sa.Column("filters", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("dictionary_rev", sa.Text(), nullable=False),
        sa.Column("extractor_rev", sa.Text(), nullable=False),
        sa.Column("schema_rev", sa.Text(), nullable=False),
        sa.Column(
            "profile_search_config",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column("matched_sources", sa.Integer(), nullable=False),
        sa.Column("matched_unique_documents", sa.Integer(), nullable=False),
        sa.Column("duplicates_removed", sa.Integer(), nullable=False),
        sa.Column("valid_unique_documents", sa.Integer(), nullable=False),
        sa.Column("unrecognized_unique_documents", sa.Integer(), nullable=False),
        sa.Column(
            "evidence_lost",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column("evidence_lost_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_career_reports"),
        sa.UniqueConstraint("id", "workspace_id", name="uq_career_reports_id_workspace"),
        sa.UniqueConstraint(
            "owner_id",
            "workspace_id",
            "operation",
            "dedup_key",
            name="uq_career_reports_idempotency",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "owner_id"],
            ["workspaces.id", "workspaces.owner_id"],
            name="fk_career_reports_workspace_owner",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint(
            f"workspace_id <> '{DEMO_WORKSPACE_ID_SQL}'",
            name="ck_career_reports_personal_only",
        ),
        sa.CheckConstraint("operation = 'career_report'", name="ck_career_reports_operation"),
        sa.CheckConstraint("length(dedup_key) = 64", name="ck_career_reports_dedup_len"),
        sa.CheckConstraint("length(request_hash) = 64", name="ck_career_reports_request_len"),
        sa.CheckConstraint(
            "jsonb_typeof(filters) = 'object'", name="ck_career_reports_filters_obj"
        ),
        sa.CheckConstraint(
            "dictionary_rev <> '' AND extractor_rev <> '' AND schema_rev <> ''",
            name="ck_career_reports_revisions_text",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(profile_search_config) = 'object'",
            name="ck_career_reports_profile_config_obj",
        ),
        sa.CheckConstraint(
            "matched_sources >= 0 AND matched_unique_documents >= 0 "
            "AND duplicates_removed >= 0 AND valid_unique_documents >= 0 "
            "AND unrecognized_unique_documents >= 0",
            name="ck_career_reports_counts",
        ),
        sa.CheckConstraint(
            "NOT evidence_lost OR evidence_lost_at IS NOT NULL",
            name="ck_career_reports_lost_shape",
        ),
    )
    op.create_index(
        "ix_career_reports_workspace_created",
        "career_reports",
        ["workspace_id", "created_at", "id"],
    )
    op.create_index("ix_career_reports_owner", "career_reports", ["owner_id"])

    op.create_table(
        "career_report_documents",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("report_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("content_hash", sa.Text(), nullable=True),
        sa.Column("representative_source_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("representative_version_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("representative_revision", sa.Integer(), nullable=False),
        sa.Column("extraction_status", sa.Text(), nullable=False),
        sa.Column("unrecognized_reason", sa.Text(), nullable=True),
        sa.Column("role", sa.Text(), nullable=True),
        sa.Column("employer", sa.Text(), nullable=True),
        sa.Column("work_mode", sa.Text(), nullable=True),
        sa.Column("language", sa.Text(), nullable=True),
        sa.Column("posted_at", sa.Date(), nullable=True),
        sa.Column("salary_min", sa.BigInteger(), nullable=True),
        sa.Column("salary_max", sa.BigInteger(), nullable=True),
        sa.Column("salary_currency", sa.Text(), nullable=True),
        sa.Column("role_source", sa.Text(), nullable=True),
        sa.Column("employer_source", sa.Text(), nullable=True),
        sa.Column("work_mode_source", sa.Text(), nullable=True),
        sa.Column("language_source", sa.Text(), nullable=True),
        sa.Column("posted_at_source", sa.Text(), nullable=True),
        sa.Column("salary_source", sa.Text(), nullable=True),
        sa.Column("requirement_lines_total", sa.Integer(), nullable=False),
        sa.Column("requirement_lines_recognized", sa.Integer(), nullable=False),
        sa.Column(
            "evidence_lost",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column("evidence_lost_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_career_report_documents"),
        sa.UniqueConstraint(
            "id",
            "report_id",
            "workspace_id",
            name="uq_career_report_documents_id_report_workspace",
        ),
        sa.ForeignKeyConstraint(
            ["report_id", "workspace_id"],
            ["career_reports.id", "career_reports.workspace_id"],
            name="fk_career_report_documents_report",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint(
            "content_hash IS NULL OR content_hash ~ '^[0-9a-f]{64}$'",
            name="ck_career_report_documents_hash",
        ),
        sa.CheckConstraint(
            "extraction_status IN ('validated','unrecognized','evidence_lost')",
            name="ck_career_report_documents_status",
        ),
        sa.CheckConstraint(
            "work_mode IS NULL OR work_mode IN ('remote','hybrid','onsite','unspecified')",
            name="ck_career_report_documents_work_mode",
        ),
        sa.CheckConstraint(
            "language IS NULL OR language IN ('en','ru','unspecified')",
            name="ck_career_report_documents_language",
        ),
        sa.CheckConstraint(
            "role_source IS NULL OR role_source IN ('text','title','metadata','missing')",
            name="ck_career_report_documents_role_source",
        ),
        sa.CheckConstraint(
            "employer_source IS NULL OR employer_source IN ('text','title','metadata','missing')",
            name="ck_career_report_documents_employer_source",
        ),
        sa.CheckConstraint(
            "work_mode_source IS NULL OR work_mode_source IN ('text','title','metadata','missing')",
            name="ck_career_report_documents_work_mode_source",
        ),
        sa.CheckConstraint(
            "language_source IS NULL OR language_source IN ('text','title','metadata','missing')",
            name="ck_career_report_documents_language_source",
        ),
        sa.CheckConstraint(
            "posted_at_source IS NULL OR posted_at_source IN ('text','title','metadata','missing')",
            name="ck_career_report_documents_posted_source",
        ),
        sa.CheckConstraint(
            "salary_source IS NULL OR salary_source IN ('text','title','metadata','missing')",
            name="ck_career_report_documents_salary_source",
        ),
        sa.CheckConstraint(
            "requirement_lines_total >= 0 AND requirement_lines_recognized >= 0 "
            "AND requirement_lines_recognized <= requirement_lines_total",
            name="ck_career_report_documents_line_counts",
        ),
        sa.CheckConstraint(
            "NOT evidence_lost OR evidence_lost_at IS NOT NULL",
            name="ck_career_report_documents_lost_time",
        ),
    )
    op.create_index(
        "uq_career_report_documents_report_hash",
        "career_report_documents",
        ["report_id", "content_hash"],
        unique=True,
        postgresql_where=sa.text("content_hash IS NOT NULL"),
    )
    op.create_index(
        "ix_career_report_documents_workspace",
        "career_report_documents",
        ["workspace_id"],
    )

    op.create_table(
        "career_report_versions",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("report_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("document_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("source_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("source_version_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("source_created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("content_hash", sa.Text(), nullable=True),
        sa.Column("representative", sa.Boolean(), nullable=False),
        sa.Column(
            "evidence_lost",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column("evidence_lost_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_career_report_versions"),
        sa.UniqueConstraint(
            "report_id",
            "source_version_id",
            name="uq_career_report_versions_src",
        ),
        sa.ForeignKeyConstraint(
            ["report_id", "workspace_id"],
            ["career_reports.id", "career_reports.workspace_id"],
            name="fk_career_report_versions_report",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["document_id", "report_id", "workspace_id"],
            [
                "career_report_documents.id",
                "career_report_documents.report_id",
                "career_report_documents.workspace_id",
            ],
            name="fk_career_report_versions_document",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint("revision >= 1", name="ck_career_report_versions_revision"),
        sa.CheckConstraint(
            "content_hash IS NULL OR content_hash ~ '^[0-9a-f]{64}$'",
            name="ck_career_report_versions_hash",
        ),
        sa.CheckConstraint(
            "NOT evidence_lost OR evidence_lost_at IS NOT NULL",
            name="ck_career_report_versions_lost_time",
        ),
    )
    op.create_index(
        "uq_career_report_versions_representative",
        "career_report_versions",
        ["document_id"],
        unique=True,
        postgresql_where=sa.text("representative AND NOT evidence_lost"),
    )
    op.create_index(
        "ix_career_report_versions_workspace_source",
        "career_report_versions",
        ["workspace_id", "source_id"],
    )
    op.create_index(
        "ix_career_report_versions_report",
        "career_report_versions",
        ["report_id"],
    )

    op.create_table(
        "career_report_requirements",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("report_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("document_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("skill_id", sa.Text(), nullable=False),
        sa.Column("skill_label", sa.Text(), nullable=False),
        sa.Column("dictionary_rev", sa.Text(), nullable=False),
        sa.Column("extracted_priority", sa.Text(), nullable=True),
        sa.Column("extracted_level", sa.Text(), nullable=False),
        sa.Column("alternative_only", sa.Boolean(), nullable=False),
        sa.Column("priority_conflict", sa.Boolean(), nullable=False),
        sa.Column("review_required", sa.Boolean(), nullable=False),
        sa.Column("reviewer_value", sa.Text(), nullable=True),
        sa.Column("effective_priority", sa.Text(), nullable=True),
        sa.Column("expected_version", sa.Integer(), nullable=False),
        sa.Column("applied_override_version", sa.Integer(), nullable=True),
        sa.Column(
            "evidence_lost",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column("evidence_lost_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_career_report_requirements"),
        sa.UniqueConstraint(
            "document_id",
            "skill_id",
            name="uq_career_report_requirements_skill",
        ),
        sa.UniqueConstraint(
            "id",
            "report_id",
            "workspace_id",
            name="uq_career_report_requirements_id_report_workspace",
        ),
        sa.ForeignKeyConstraint(
            ["report_id", "workspace_id"],
            ["career_reports.id", "career_reports.workspace_id"],
            name="fk_career_report_requirements_report",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["document_id", "report_id", "workspace_id"],
            [
                "career_report_documents.id",
                "career_report_documents.report_id",
                "career_report_documents.workspace_id",
            ],
            name="fk_career_report_requirements_document",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint(
            "extracted_priority IS NULL OR extracted_priority IN "
            "('required','preferred','ambiguous')",
            name="ck_career_report_requirements_extracted_priority",
        ),
        sa.CheckConstraint(
            "extracted_level IN ('basic','working','strong','unspecified')",
            name="ck_career_report_requirements_extracted_level",
        ),
        sa.CheckConstraint(
            "reviewer_value IS NULL OR reviewer_value IN ('required','preferred','ambiguous')",
            name="ck_career_report_requirements_reviewer_value",
        ),
        sa.CheckConstraint(
            "effective_priority IS NULL OR effective_priority IN "
            "('required','preferred','ambiguous')",
            name="ck_career_report_requirements_effective_priority",
        ),
        sa.CheckConstraint(
            "(alternative_only AND (extracted_priority IS NULL OR review_required)) "
            "OR (NOT alternative_only AND extracted_priority IS NOT NULL) "
            "OR review_required",
            name="ck_career_report_requirements_alternative_shape",
        ),
        sa.CheckConstraint(
            "(reviewer_value IS NULL AND applied_override_version IS NULL "
            "AND expected_version = 1 AND effective_priority IS NOT DISTINCT FROM "
            "extracted_priority) OR (reviewer_value IS NOT NULL "
            "AND applied_override_version = expected_version AND expected_version >= 2 "
            "AND effective_priority = reviewer_value)",
            name="ck_career_report_requirements_override_shape",
        ),
        sa.CheckConstraint(
            "expected_version >= 1",
            name="ck_career_report_requirements_expected_version",
        ),
        sa.CheckConstraint(
            "NOT evidence_lost OR evidence_lost_at IS NOT NULL",
            name="ck_career_report_requirements_lost_time",
        ),
    )
    op.create_index(
        "ix_career_report_requirements_report_skill",
        "career_report_requirements",
        ["report_id", "skill_id"],
    )
    op.create_index(
        "ix_career_report_requirements_document",
        "career_report_requirements",
        ["document_id"],
    )

    op.create_table(
        "requirement_evidence",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("requirement_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("report_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("document_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("char_start", sa.Integer(), nullable=True),
        sa.Column("char_end", sa.Integer(), nullable=True),
        sa.Column("match_char_start", sa.Integer(), nullable=True),
        sa.Column("match_char_end", sa.Integer(), nullable=True),
        sa.Column("quote", sa.Text(), nullable=True),
        sa.Column("page", sa.Integer(), nullable=True),
        sa.Column("heading", sa.Text(), nullable=True),
        sa.Column("content_hash", sa.Text(), nullable=True),
        sa.Column("priority", sa.Text(), nullable=False),
        sa.Column("level", sa.Text(), nullable=False),
        sa.Column("group_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("alternative_index", sa.Integer(), nullable=True),
        sa.Column("review_required", sa.Boolean(), nullable=False),
        sa.Column(
            "evidence_lost",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column("evidence_lost_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_requirement_evidence"),
        sa.ForeignKeyConstraint(
            ["requirement_id", "report_id", "workspace_id"],
            [
                "career_report_requirements.id",
                "career_report_requirements.report_id",
                "career_report_requirements.workspace_id",
            ],
            name="fk_requirement_evidence_requirement",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["document_id", "report_id", "workspace_id"],
            [
                "career_report_documents.id",
                "career_report_documents.report_id",
                "career_report_documents.workspace_id",
            ],
            name="fk_requirement_evidence_document",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint(
            "priority IN ('required','preferred','ambiguous')",
            name="ck_requirement_evidence_priority",
        ),
        sa.CheckConstraint(
            "level IN ('basic','working','strong','unspecified')",
            name="ck_requirement_evidence_level",
        ),
        sa.CheckConstraint(
            "(group_id IS NULL) = (alternative_index IS NULL)",
            name="ck_requirement_evidence_group_pair",
        ),
        sa.CheckConstraint(
            "NOT evidence_lost OR (quote IS NULL AND char_start IS NULL AND char_end IS NULL "
            "AND match_char_start IS NULL AND match_char_end IS NULL AND page IS NULL "
            "AND heading IS NULL AND content_hash IS NULL AND evidence_lost_at IS NOT NULL)",
            name="ck_requirement_evidence_lost_shape",
        ),
        sa.CheckConstraint(
            "evidence_lost OR (quote IS NOT NULL AND length(quote) BETWEEN 1 AND 1000 "
            "AND char_start IS NOT NULL AND char_start >= 0 AND char_end IS NOT NULL "
            "AND char_end > char_start AND length(quote) = char_end - char_start "
            "AND match_char_start IS NOT NULL AND match_char_end IS NOT NULL "
            "AND match_char_start >= char_start AND match_char_end <= char_end "
            "AND match_char_end > match_char_start "
            "AND content_hash IS NOT NULL AND content_hash ~ '^[0-9a-f]{64}$' "
            "AND (page IS NULL OR page >= 1) "
            "AND (heading IS NULL OR length(heading) <= 500) "
            "AND evidence_lost_at IS NULL)",
            name="ck_requirement_evidence_live_shape",
        ),
    )
    op.create_index(
        "ix_requirement_evidence_requirement",
        "requirement_evidence",
        ["requirement_id"],
    )
    op.create_index("ix_requirement_evidence_report", "requirement_evidence", ["report_id"])
    op.create_index("ix_requirement_evidence_document", "requirement_evidence", ["document_id"])
    op.create_index(
        "ix_requirement_evidence_group",
        "requirement_evidence",
        ["group_id"],
        postgresql_where=sa.text("group_id IS NOT NULL"),
    )

    op.create_table(
        "requirement_overrides",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("source_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("source_version_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("content_hash", sa.Text(), nullable=False),
        sa.Column("skill_id", sa.Text(), nullable=False),
        sa.Column("dictionary_rev", sa.Text(), nullable=False),
        sa.Column("reviewer_value", sa.Text(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_requirement_overrides"),
        sa.UniqueConstraint(
            "workspace_id",
            "source_id",
            "content_hash",
            "skill_id",
            "dictionary_rev",
            name="uq_requirement_overrides_key",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name="fk_requirement_overrides_workspace",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint(
            "content_hash ~ '^[0-9a-f]{64}$'",
            name="ck_requirement_overrides_hash",
        ),
        sa.CheckConstraint(
            "reviewer_value IN ('required','preferred','ambiguous')",
            name="ck_requirement_overrides_value",
        ),
        sa.CheckConstraint("version >= 2", name="ck_requirement_overrides_version"),
    )
    op.create_index(
        "ix_requirement_overrides_workspace_source",
        "requirement_overrides",
        ["workspace_id", "source_id"],
    )

    op.create_table(
        "career_report_profile_evidence",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("report_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("skill_id", sa.Text(), nullable=False),
        sa.Column("skill_label", sa.Text(), nullable=False),
        sa.Column("source_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("source_version_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("source_kind", sa.Text(), nullable=False),
        sa.Column("classification", sa.Text(), nullable=False),
        sa.Column("char_start", sa.Integer(), nullable=True),
        sa.Column("char_end", sa.Integer(), nullable=True),
        sa.Column("quote", sa.Text(), nullable=True),
        sa.Column("page", sa.Integer(), nullable=True),
        sa.Column("heading", sa.Text(), nullable=True),
        sa.Column("content_hash", sa.Text(), nullable=True),
        sa.Column(
            "evidence_lost",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column("evidence_lost_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_career_report_profile_evidence"),
        sa.ForeignKeyConstraint(
            ["report_id", "workspace_id"],
            ["career_reports.id", "career_reports.workspace_id"],
            name="fk_career_report_profile_evidence_report",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint(
            "source_kind IN ('resume','project','course')",
            name="ck_career_report_profile_evidence_kind",
        ),
        sa.CheckConstraint(
            "classification IN ('resume_experience','project_practice','learning_only',"
            "'negative','intention','unclassified')",
            name="ck_career_report_profile_evidence_classification",
        ),
        sa.CheckConstraint(
            "NOT evidence_lost OR (quote IS NULL AND char_start IS NULL AND char_end IS NULL "
            "AND page IS NULL AND heading IS NULL AND content_hash IS NULL "
            "AND evidence_lost_at IS NOT NULL)",
            name="ck_career_report_profile_evidence_lost_shape",
        ),
        sa.CheckConstraint(
            "evidence_lost OR (quote IS NOT NULL AND length(quote) BETWEEN 1 AND 1000 "
            "AND char_start IS NOT NULL AND char_start >= 0 AND char_end IS NOT NULL "
            "AND char_end > char_start AND length(quote) = char_end - char_start "
            "AND content_hash IS NOT NULL AND content_hash ~ '^[0-9a-f]{64}$' "
            "AND (page IS NULL OR page >= 1) "
            "AND (heading IS NULL OR length(heading) <= 500) "
            "AND evidence_lost_at IS NULL)",
            name="ck_career_report_profile_evidence_live_shape",
        ),
    )
    op.create_index(
        "uq_career_report_profile_evidence_live_span",
        "career_report_profile_evidence",
        ["report_id", "skill_id", "source_version_id", "char_start", "char_end"],
        unique=True,
        postgresql_where=sa.text("NOT evidence_lost"),
    )
    op.create_index(
        "ix_career_report_profile_evidence_report_skill",
        "career_report_profile_evidence",
        ["report_id", "skill_id"],
    )
    op.create_index(
        "ix_career_report_profile_evidence_workspace_source",
        "career_report_profile_evidence",
        ["workspace_id", "source_id"],
    )


def _create_triggers() -> None:
    op.execute(
        """
        CREATE OR REPLACE FUNCTION career_reports_guard() RETURNS trigger AS $$
        BEGIN
            IF TG_OP = 'INSERT' THEN
                IF NEW.evidence_lost THEN
                    RAISE EXCEPTION 'career_reports must be inserted live';
                END IF;
                RETURN NEW;
            END IF;
            IF NEW.id = OLD.id
               AND NEW.workspace_id = OLD.workspace_id
               AND NEW.owner_id = OLD.owner_id
               AND NEW.operation = OLD.operation
               AND NEW.dedup_key = OLD.dedup_key
               AND NEW.request_hash = OLD.request_hash
               AND NEW.filters IS NOT DISTINCT FROM OLD.filters
               AND NEW.dictionary_rev = OLD.dictionary_rev
               AND NEW.extractor_rev = OLD.extractor_rev
               AND NEW.schema_rev = OLD.schema_rev
               AND NEW.profile_search_config IS NOT DISTINCT FROM OLD.profile_search_config
               AND NEW.matched_sources = OLD.matched_sources
               AND NEW.matched_unique_documents = OLD.matched_unique_documents
               AND NEW.duplicates_removed = OLD.duplicates_removed
               AND NEW.valid_unique_documents = OLD.valid_unique_documents
               AND NEW.unrecognized_unique_documents = OLD.unrecognized_unique_documents
               AND NEW.created_at = OLD.created_at
               AND NEW.updated_at IS DISTINCT FROM OLD.updated_at
               AND NEW.evidence_lost
               AND (OLD.evidence_lost = false OR NEW.evidence_lost_at = OLD.evidence_lost_at)
               AND NEW.evidence_lost_at IS NOT NULL
               AND (OLD.evidence_lost = false OR NEW.evidence_lost_at IS NOT NULL) THEN
                RETURN NEW;
            END IF;
            RAISE EXCEPTION 'career_reports are immutable except evidence loss';
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER career_reports_guard
        BEFORE INSERT OR UPDATE ON career_reports
        FOR EACH ROW EXECUTE FUNCTION career_reports_guard();
        """
    )
    op.execute(
        """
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
    )
    op.execute(
        """
        CREATE TRIGGER career_report_documents_guard
        BEFORE INSERT OR UPDATE ON career_report_documents
        FOR EACH ROW EXECUTE FUNCTION career_report_documents_guard();
        """
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION career_report_versions_guard() RETURNS trigger AS $$
        BEGIN
            IF TG_OP = 'INSERT' THEN
                IF NEW.evidence_lost OR NEW.content_hash IS NULL THEN
                    RAISE EXCEPTION 'career_report_versions must be inserted live';
                END IF;
                RETURN NEW;
            END IF;
            IF OLD.evidence_lost THEN
                RAISE EXCEPTION 'lost career_report_versions cannot be altered';
            END IF;
            IF NEW.evidence_lost THEN
                IF NEW.evidence_lost_at IS NOT NULL
                   AND NEW.content_hash IS NULL
                   AND NEW.representative = false
                   AND NEW.id = OLD.id AND NEW.report_id = OLD.report_id
                   AND NEW.workspace_id = OLD.workspace_id
                   AND NEW.document_id = OLD.document_id
                   AND NEW.source_id = OLD.source_id
                   AND NEW.source_version_id = OLD.source_version_id
                   AND NEW.source_created_at = OLD.source_created_at
                   AND NEW.revision = OLD.revision
                   AND NEW.created_at = OLD.created_at THEN
                    RETURN NEW;
                END IF;
                RAISE EXCEPTION 'career_report_versions loss transition must clear hash';
            END IF;
            IF NEW.id = OLD.id AND NEW.report_id = OLD.report_id
               AND NEW.workspace_id = OLD.workspace_id
               AND NEW.document_id = OLD.document_id
               AND NEW.source_id = OLD.source_id
               AND NEW.source_version_id = OLD.source_version_id
               AND NEW.source_created_at = OLD.source_created_at
               AND NEW.revision = OLD.revision
               AND NEW.content_hash = OLD.content_hash
               AND NEW.created_at = OLD.created_at
               AND NEW.evidence_lost = false
               AND NEW.evidence_lost_at IS NULL THEN
                RETURN NEW;
            END IF;
            RAISE EXCEPTION 'career_report_versions are immutable except representative or loss';
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER career_report_versions_guard
        BEFORE INSERT OR UPDATE ON career_report_versions
        FOR EACH ROW EXECUTE FUNCTION career_report_versions_guard();
        """
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION career_report_requirements_guard() RETURNS trigger AS $$
        BEGIN
            IF TG_OP = 'INSERT' THEN
                RETURN NEW;
            END IF;
            IF OLD.evidence_lost THEN
                RAISE EXCEPTION 'lost career_report_requirements cannot be altered';
            END IF;
            IF NEW.evidence_lost THEN
                IF NEW.evidence_lost_at IS NOT NULL
                   AND NEW.id = OLD.id AND NEW.report_id = OLD.report_id
                   AND NEW.workspace_id = OLD.workspace_id
                   AND NEW.document_id = OLD.document_id
                   AND NEW.skill_id = OLD.skill_id AND NEW.skill_label = OLD.skill_label
                   AND NEW.dictionary_rev = OLD.dictionary_rev
                   AND NEW.extracted_priority IS NOT DISTINCT FROM OLD.extracted_priority
                   AND NEW.extracted_level = OLD.extracted_level
                   AND NEW.alternative_only = OLD.alternative_only
                   AND NEW.priority_conflict = OLD.priority_conflict
                   AND NEW.review_required = OLD.review_required
                   AND NEW.reviewer_value IS NOT DISTINCT FROM OLD.reviewer_value
                   AND NEW.effective_priority IS NOT DISTINCT FROM OLD.effective_priority
                   AND NEW.expected_version = OLD.expected_version
                   AND NEW.applied_override_version IS NOT DISTINCT FROM
                       OLD.applied_override_version
                   AND NEW.created_at = OLD.created_at
                   AND NEW.updated_at = OLD.updated_at THEN
                    RETURN NEW;
                END IF;
                RAISE EXCEPTION 'requirement loss transition must only mark loss';
            END IF;
            IF NEW.id = OLD.id AND NEW.report_id = OLD.report_id
               AND NEW.workspace_id = OLD.workspace_id
               AND NEW.document_id = OLD.document_id
               AND NEW.skill_id = OLD.skill_id AND NEW.skill_label = OLD.skill_label
               AND NEW.dictionary_rev = OLD.dictionary_rev
               AND NEW.extracted_priority IS NOT DISTINCT FROM OLD.extracted_priority
               AND NEW.extracted_level = OLD.extracted_level
               AND NEW.alternative_only = OLD.alternative_only
               AND NEW.priority_conflict = OLD.priority_conflict
               AND NEW.review_required = OLD.review_required
               AND NEW.evidence_lost = false AND NEW.evidence_lost_at IS NULL
               AND NEW.created_at = OLD.created_at
               AND NEW.updated_at >= OLD.updated_at THEN
                RETURN NEW;
            END IF;
            RAISE EXCEPTION 'career_report_requirements are immutable except override or loss';
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER career_report_requirements_guard
        BEFORE INSERT OR UPDATE ON career_report_requirements
        FOR EACH ROW EXECUTE FUNCTION career_report_requirements_guard();
        """
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION requirement_evidence_guard() RETURNS trigger AS $$
        BEGIN
            IF TG_OP = 'INSERT' THEN
                IF NEW.evidence_lost THEN
                    RAISE EXCEPTION 'requirement_evidence must be inserted live';
                END IF;
                RETURN NEW;
            END IF;
            IF OLD.evidence_lost THEN
                RAISE EXCEPTION 'lost requirement_evidence cannot be altered';
            END IF;
            IF NEW.evidence_lost THEN
                IF NEW.evidence_lost_at IS NOT NULL
                   AND NEW.quote IS NULL AND NEW.char_start IS NULL
                   AND NEW.char_end IS NULL AND NEW.match_char_start IS NULL
                   AND NEW.match_char_end IS NULL AND NEW.page IS NULL
                   AND NEW.heading IS NULL AND NEW.content_hash IS NULL
                   AND NEW.id = OLD.id AND NEW.requirement_id = OLD.requirement_id
                   AND NEW.report_id = OLD.report_id
                   AND NEW.workspace_id = OLD.workspace_id
                   AND NEW.document_id = OLD.document_id
                   AND NEW.priority = OLD.priority AND NEW.level = OLD.level
                   AND NEW.group_id IS NOT DISTINCT FROM OLD.group_id
                   AND NEW.alternative_index IS NOT DISTINCT FROM OLD.alternative_index
                   AND NEW.review_required = OLD.review_required
                   AND NEW.created_at = OLD.created_at THEN
                    RETURN NEW;
                END IF;
                RAISE EXCEPTION 'requirement_evidence loss transition must scrub excerpts';
            END IF;
            IF coalesce(current_setting('scout.allow_evidence_repage', true), '') = 'on'
               AND NEW.id = OLD.id AND NEW.requirement_id = OLD.requirement_id
               AND NEW.report_id = OLD.report_id
               AND NEW.workspace_id = OLD.workspace_id
               AND NEW.document_id = OLD.document_id
               AND NEW.quote IS NOT DISTINCT FROM OLD.quote
               AND NEW.char_start IS NOT DISTINCT FROM OLD.char_start
               AND NEW.char_end IS NOT DISTINCT FROM OLD.char_end
               AND NEW.match_char_start IS NOT DISTINCT FROM OLD.match_char_start
               AND NEW.match_char_end IS NOT DISTINCT FROM OLD.match_char_end
               AND NEW.heading IS NOT DISTINCT FROM OLD.heading
               AND NEW.content_hash IS NOT DISTINCT FROM OLD.content_hash
               AND NEW.priority = OLD.priority AND NEW.level = OLD.level
               AND NEW.group_id IS NOT DISTINCT FROM OLD.group_id
               AND NEW.alternative_index IS NOT DISTINCT FROM OLD.alternative_index
               AND NEW.review_required = OLD.review_required
               AND NEW.evidence_lost = false AND NEW.evidence_lost_at IS NULL
               AND NEW.created_at = OLD.created_at THEN
                RETURN NEW;
            END IF;
            RAISE EXCEPTION 'requirement_evidence is immutable except repagination or loss';
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER requirement_evidence_guard
        BEFORE INSERT OR UPDATE ON requirement_evidence
        FOR EACH ROW EXECUTE FUNCTION requirement_evidence_guard();
        """
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION career_report_profile_evidence_guard() RETURNS trigger AS $$
        BEGIN
            IF TG_OP = 'INSERT' THEN
                IF NEW.evidence_lost THEN
                    RAISE EXCEPTION 'career_report_profile_evidence must be inserted live';
                END IF;
                RETURN NEW;
            END IF;
            IF OLD.evidence_lost THEN
                RAISE EXCEPTION 'lost career_report_profile_evidence cannot be altered';
            END IF;
            IF NEW.evidence_lost THEN
                IF NEW.evidence_lost_at IS NOT NULL
                   AND NEW.quote IS NULL AND NEW.char_start IS NULL AND NEW.char_end IS NULL
                   AND NEW.page IS NULL AND NEW.heading IS NULL
                   AND NEW.content_hash IS NULL
                   AND NEW.id = OLD.id AND NEW.report_id = OLD.report_id
                   AND NEW.workspace_id = OLD.workspace_id
                   AND NEW.skill_id = OLD.skill_id AND NEW.skill_label = OLD.skill_label
                   AND NEW.source_id = OLD.source_id
                   AND NEW.source_version_id = OLD.source_version_id
                   AND NEW.source_kind = OLD.source_kind
                   AND NEW.classification = OLD.classification
                   AND NEW.created_at = OLD.created_at THEN
                    RETURN NEW;
                END IF;
                RAISE EXCEPTION 'profile evidence loss transition must scrub excerpts';
            END IF;
            RAISE EXCEPTION 'career_report_profile_evidence is immutable except loss';
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER career_report_profile_evidence_guard
        BEFORE INSERT OR UPDATE ON career_report_profile_evidence
        FOR EACH ROW EXECUTE FUNCTION career_report_profile_evidence_guard();
        """
    )
    for table_name in (
        "career_reports",
        "career_report_documents",
        "career_report_versions",
        "career_report_requirements",
        "requirement_evidence",
        "career_report_profile_evidence",
    ):
        op.execute(
            f"""
            CREATE OR REPLACE FUNCTION {table_name}_no_delete() RETURNS trigger AS $$
            BEGIN
                IF coalesce(current_setting('scout.allow_report_history_delete', true), '')
                   <> 'on' THEN
                    RAISE EXCEPTION '{table_name} can only be deleted by history cleanup';
                END IF;
                RETURN OLD;
            END;
            $$ LANGUAGE plpgsql;
            CREATE TRIGGER {table_name}_no_delete
            BEFORE DELETE ON {table_name}
            FOR EACH ROW EXECUTE FUNCTION {table_name}_no_delete();
            """
        )


def upgrade() -> None:
    _create_tables()
    _create_triggers()


def downgrade() -> None:
    bind = op.get_bind()
    op.execute(
        "LOCK TABLE career_reports, career_report_documents, career_report_versions, "
        "career_report_requirements, requirement_evidence, requirement_overrides, "
        "career_report_profile_evidence IN ACCESS EXCLUSIVE MODE"
    )
    if (
        bind.execute(sa.text("SELECT 1 FROM career_reports LIMIT 1")).scalar_one_or_none()
        is not None
    ):
        raise RuntimeError("Cannot downgrade S07 while career reports exist")
    for table_name in (
        "career_reports",
        "career_report_documents",
        "career_report_versions",
        "career_report_requirements",
        "requirement_evidence",
        "career_report_profile_evidence",
    ):
        op.execute(f"DROP TRIGGER IF EXISTS {table_name}_no_delete ON {table_name}")
        op.execute(f"DROP FUNCTION IF EXISTS {table_name}_no_delete()")
    for function_name in (
        "career_reports_guard",
        "career_report_documents_guard",
        "career_report_versions_guard",
        "career_report_requirements_guard",
        "requirement_evidence_guard",
        "career_report_profile_evidence_guard",
    ):
        table_name = function_name[: -len("_guard")]
        op.execute(f"DROP TRIGGER IF EXISTS {function_name} ON {table_name}")
        op.execute(f"DROP FUNCTION IF EXISTS {function_name}()")
    op.drop_table("career_report_profile_evidence")
    op.drop_table("requirement_evidence")
    op.drop_table("career_report_requirements")
    op.drop_table("career_report_versions")
    op.drop_table("career_report_documents")
    op.drop_table("requirement_overrides")
    op.drop_table("career_reports")
