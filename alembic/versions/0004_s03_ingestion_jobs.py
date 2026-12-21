import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op
from scout.corpus.ids import DEMO_WORKSPACE_ID

revision = "0004_s03_ingestion_jobs"
down_revision = "0003_s02_workspaces_versions"
branch_labels = None
depends_on = None

DEMO_ID = str(DEMO_WORKSPACE_ID)


def _create_ingestion_jobs() -> None:
    op.create_table(
        "ingestion_jobs",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("owner_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("source_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("operation", sa.Text(), nullable=False),
        sa.Column("dedup_key", sa.Text(), nullable=False),
        sa.Column("request_hash", sa.Text(), nullable=False),
        sa.Column("input_kind", sa.Text(), nullable=False),
        sa.Column("file_format", sa.Text(), nullable=False),
        sa.Column("original_key", sa.Text(), nullable=True),
        sa.Column("original_sha256", sa.Text(), nullable=True),
        sa.Column("original_size", sa.BigInteger(), nullable=True),
        sa.Column("version_title", sa.Text(), nullable=True),
        sa.Column(
            "version_metadata",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("base_version_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("result_version_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "stage",
            sa.Text(),
            nullable=False,
            server_default=sa.text("'queued'"),
        ),
        sa.Column("error_code", sa.Text(), nullable=True),
        sa.Column("page_count", sa.Integer(), nullable=True),
        sa.Column("attempt", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("max_attempts", sa.Integer(), nullable=False, server_default=sa.text("3")),
        sa.Column("lease_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("lease_renewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "checkpoint",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_ingestion_jobs"),
        sa.UniqueConstraint(
            "owner_id",
            "workspace_id",
            "operation",
            "dedup_key",
            name="uq_ingestion_jobs_idempotency",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "owner_id"],
            ["workspaces.id", "workspaces.owner_id"],
            name="fk_ingestion_jobs_workspace_owner",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "source_id"],
            ["sources.workspace_id", "sources.id"],
            name="fk_ingestion_jobs_source_same_workspace",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "source_id", "base_version_id"],
            [
                "source_versions.workspace_id",
                "source_versions.source_id",
                "source_versions.id",
            ],
            name="fk_ingestion_jobs_base_version_same_source",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "source_id", "result_version_id"],
            [
                "source_versions.workspace_id",
                "source_versions.source_id",
                "source_versions.id",
            ],
            name="fk_ingestion_jobs_result_version_same_source",
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint(
            f"workspace_id <> '{DEMO_ID}'",
            name="ck_ingestion_jobs_personal_only",
        ),
        sa.CheckConstraint(
            "operation IN ('create_source', 'create_version')",
            name="ck_ingestion_jobs_operation",
        ),
        sa.CheckConstraint(
            "input_kind IN ('text', 'upload')",
            name="ck_ingestion_jobs_input_kind",
        ),
        sa.CheckConstraint(
            "file_format IN ('txt', 'md', 'pdf', 'text')",
            name="ck_ingestion_jobs_file_format",
        ),
        sa.CheckConstraint(
            "stage IN ('queued','parsing','chunking','embedding','ready','failed','cancelled')",
            name="ck_ingestion_jobs_stage",
        ),
        sa.CheckConstraint(
            "(stage = 'parsing') = (lease_until IS NOT NULL)",
            name="ck_ingestion_jobs_parsing_lease",
        ),
        sa.CheckConstraint(
            "stage <> 'parsing' OR attempt > 0",
            name="ck_ingestion_jobs_parsing_attempt",
        ),
        sa.CheckConstraint("attempt >= 0", name="ck_ingestion_jobs_attempt_nonnegative"),
        sa.CheckConstraint("attempt <= max_attempts", name="ck_ingestion_jobs_attempt_limit"),
        sa.CheckConstraint("max_attempts >= 1", name="ck_ingestion_jobs_max_attempts"),
        sa.CheckConstraint("length(dedup_key) = 64", name="ck_ingestion_jobs_dedup_key_len"),
        sa.CheckConstraint("length(request_hash) = 64", name="ck_ingestion_jobs_request_hash_len"),
        sa.CheckConstraint(
            "original_sha256 IS NULL OR length(original_sha256) = 64",
            name="ck_ingestion_jobs_original_sha_len",
        ),
        sa.CheckConstraint(
            "original_size IS NULL OR original_size >= 0",
            name="ck_ingestion_jobs_original_size",
        ),
        sa.CheckConstraint(
            "page_count IS NULL OR page_count >= 0",
            name="ck_ingestion_jobs_page_count",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(version_metadata) = 'object'",
            name="ck_ingestion_jobs_version_metadata_object",
        ),
        sa.CheckConstraint(
            "jsonb_typeof(checkpoint) = 'object'",
            name="ck_ingestion_jobs_checkpoint_object",
        ),
    )
    op.create_index(
        "ix_ingestion_jobs_claim",
        "ingestion_jobs",
        ["stage", "lease_until", "created_at", "id"],
    )
    op.create_index(
        "ix_ingestion_jobs_source",
        "ingestion_jobs",
        ["workspace_id", "source_id", "created_at"],
    )
    op.create_index("ix_ingestion_jobs_owner", "ingestion_jobs", ["owner_id"])
    op.create_index(
        "ix_ingestion_jobs_original_key",
        "ingestion_jobs",
        ["original_key"],
        postgresql_where=sa.text("original_key IS NOT NULL"),
    )


def _create_storage_cleanup() -> None:
    op.create_table(
        "storage_cleanup",
        sa.Column("object_key", sa.Text(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("owner_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("attempt_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error_type", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("object_key", name="pk_storage_cleanup"),
        sa.CheckConstraint("reason <> ''", name="ck_storage_cleanup_reason"),
        sa.CheckConstraint("attempt_count >= 0", name="ck_storage_cleanup_attempt_count"),
    )
    op.create_index(
        "ix_storage_cleanup_due",
        "storage_cleanup",
        ["next_attempt_at", "object_key"],
    )


def _add_source_version_columns() -> None:
    op.add_column(
        "source_versions",
        sa.Column(
            "page_map",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text(
                '\'{"schema":"scout-page-map-v1","page_count": 0,"pages":[]}\'::jsonb'
            ),
        ),
    )
    op.add_column(
        "source_versions",
        sa.Column("page_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
    )
    op.add_column("source_versions", sa.Column("original_key", sa.Text(), nullable=True))
    op.create_index(
        "ix_source_versions_original_key",
        "source_versions",
        ["original_key"],
        postgresql_where=sa.text("original_key IS NOT NULL"),
    )
    op.create_check_constraint(
        "ck_source_versions_page_map_object",
        "source_versions",
        "jsonb_typeof(page_map) = 'object'",
    )
    op.create_check_constraint(
        "ck_source_versions_page_count",
        "source_versions",
        "page_count >= 0",
    )


def upgrade() -> None:
    _create_ingestion_jobs()
    _create_storage_cleanup()
    _add_source_version_columns()


def downgrade() -> None:
    conn = op.get_bind()
    conn.execute(
        sa.text(
            "LOCK TABLE ingestion_jobs, storage_cleanup, source_versions IN ACCESS EXCLUSIVE MODE"
        )
    )
    job_count = int(conn.execute(sa.text("SELECT count(*) FROM ingestion_jobs")).scalar_one())
    cleanup_count = int(conn.execute(sa.text("SELECT count(*) FROM storage_cleanup")).scalar_one())
    original_count = int(
        conn.execute(
            sa.text("SELECT count(*) FROM source_versions WHERE original_key IS NOT NULL")
        ).scalar_one()
    )
    if job_count or cleanup_count or original_count:
        raise RuntimeError(
            "Cannot downgrade S03 while ingestion jobs, cleanup entries "
            "or original file references exist"
        )
    op.drop_constraint("ck_source_versions_page_map_object", "source_versions", type_="check")
    op.drop_constraint("ck_source_versions_page_count", "source_versions", type_="check")
    op.drop_index("ix_source_versions_original_key", table_name="source_versions")
    op.drop_column("source_versions", "original_key")
    op.drop_column("source_versions", "page_count")
    op.drop_column("source_versions", "page_map")
    op.drop_index("ix_storage_cleanup_due", table_name="storage_cleanup")
    op.drop_table("storage_cleanup")
    op.drop_index("ix_ingestion_jobs_original_key", table_name="ingestion_jobs")
    op.drop_index("ix_ingestion_jobs_owner", table_name="ingestion_jobs")
    op.drop_index("ix_ingestion_jobs_source", table_name="ingestion_jobs")
    op.drop_index("ix_ingestion_jobs_claim", table_name="ingestion_jobs")
    op.drop_table("ingestion_jobs")
