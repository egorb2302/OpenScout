import json
from datetime import UTC, datetime
from typing import Any, cast

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op
from scout.corpus.generator import CorpusDocument, DocumentKind, audit_corpus, load_corpus
from scout.corpus.ids import DEMO_WORKSPACE_ID, LOCAL_OWNER_ID

revision = "0003_s02_workspaces_versions"
down_revision = "0002_s01_metadata_object"
branch_labels = None
depends_on = None

DEMO_ID = str(DEMO_WORKSPACE_ID)
OWNER_ID = str(LOCAL_OWNER_ID)
DEMO_TITLE = "Demo workspace"


def _now() -> datetime:
    return datetime.now(UTC)


def _create_workspaces() -> None:
    op.create_table(
        "workspaces",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("owner_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("template", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.PrimaryKeyConstraint("id", name="pk_workspaces"),
        sa.UniqueConstraint("id", "owner_id", name="uq_workspaces_id_owner"),
        sa.CheckConstraint(
            f"((id = '{DEMO_ID}' AND template = 'demo') OR "
            f"(id <> '{DEMO_ID}' AND template IN ('career_intelligence', 'custom')))",
            name="ck_workspaces_demo_template_binding",
        ),
    )
    op.create_index("ix_workspaces_owner_id", "workspaces", ["owner_id"])


def _create_contents() -> None:
    op.create_table(
        "contents",
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("content_hash", sa.Text(), nullable=False),
        sa.Column("normalized_text", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name="fk_contents_workspace",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("workspace_id", "content_hash", name="pk_contents"),
        sa.CheckConstraint("length(content_hash) = 64", name="ck_contents_hash_len"),
        sa.CheckConstraint(
            "length(normalized_text) BETWEEN 1 AND 300000",
            name="ck_contents_text_len",
        ),
    )


def _create_sources() -> None:
    op.create_table(
        "sources",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("owner_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("title", sa.Text(), nullable=True),
        sa.Column("source_uri", sa.Text(), nullable=True),
        sa.Column("slug", sa.Text(), nullable=True),
        sa.Column("current_version_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("excluded", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.PrimaryKeyConstraint("id", name="pk_sources"),
        sa.UniqueConstraint("workspace_id", "id", name="uq_sources_workspace_id"),
        sa.ForeignKeyConstraint(
            ["workspace_id", "owner_id"],
            ["workspaces.id", "workspaces.owner_id"],
            name="fk_sources_workspace_owner",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint(
            "kind IN ('vacancy', 'resume', 'project', 'course', 'note')",
            name="ck_sources_kind",
        ),
        sa.CheckConstraint(
            "deleted_at IS NOT NULL OR title IS NOT NULL",
            name="ck_sources_active_title",
        ),
    )
    op.create_index(
        "uq_sources_workspace_slug",
        "sources",
        ["workspace_id", "slug"],
        unique=True,
        postgresql_where=sa.text("slug IS NOT NULL"),
    )
    op.create_index("ix_sources_workspace_kind", "sources", ["workspace_id", "kind"])
    op.create_index("ix_sources_workspace_deleted", "sources", ["workspace_id", "deleted_at"])
    op.create_index("ix_sources_owner_id", "sources", ["owner_id"])


def _create_source_versions() -> None:
    op.create_table(
        "source_versions",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("source_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("content_hash", sa.Text(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column(
            "parser_rev",
            sa.Text(),
            nullable=False,
            server_default=sa.text("'plain-v1'"),
        ),
        sa.Column(
            "metadata",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("corpus_revision", sa.Text(), nullable=True),
        sa.Column("synthetic", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("origin", sa.Text(), nullable=False, server_default=sa.text("'user'")),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.PrimaryKeyConstraint("id", name="pk_source_versions"),
        sa.UniqueConstraint(
            "source_id",
            "revision",
            name="uq_source_versions_source_revision",
        ),
        sa.UniqueConstraint(
            "workspace_id",
            "source_id",
            "id",
            name="uq_source_versions_workspace_source_id",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "source_id"],
            ["sources.workspace_id", "sources.id"],
            name="fk_source_versions_source_same_workspace",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "content_hash"],
            ["contents.workspace_id", "contents.content_hash"],
            name="fk_source_versions_content_same_workspace",
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint("length(content_hash) = 64", name="ck_source_versions_hash_len"),
        sa.CheckConstraint("revision >= 1", name="ck_source_versions_revision"),
        sa.CheckConstraint(
            "jsonb_typeof(metadata) = 'object'",
            name="ck_source_versions_metadata_object",
        ),
        sa.CheckConstraint(
            "origin IN ('synthetic', 'user')",
            name="ck_source_versions_origin",
        ),
    )
    op.create_index(
        "ix_source_versions_workspace_source",
        "source_versions",
        ["workspace_id", "source_id"],
    )
    op.create_index(
        "ix_source_versions_workspace_content",
        "source_versions",
        ["workspace_id", "content_hash"],
    )


def _create_triggers() -> None:
    op.execute(
        f"""
        CREATE OR REPLACE FUNCTION contents_immutable() RETURNS trigger AS $$
        BEGIN
            IF TG_OP = 'UPDATE' THEN
                RAISE EXCEPTION 'contents rows are immutable';
            END IF;
            IF coalesce(current_setting('scout.allow_content_delete', true), '') <> 'on' THEN
                RAISE EXCEPTION 'contents rows can only be deleted by cleanup';
            END IF;
            IF OLD.workspace_id::text = '{DEMO_ID}' THEN
                RAISE EXCEPTION 'demo contents cannot be deleted';
            END IF;
            IF EXISTS (
                SELECT 1 FROM workspaces w
                WHERE w.id = OLD.workspace_id AND w.template = 'demo'
            ) THEN
                RAISE EXCEPTION 'demo contents cannot be deleted';
            END IF;
            IF EXISTS (
                SELECT 1 FROM source_versions v
                WHERE v.workspace_id = OLD.workspace_id
                  AND v.content_hash = OLD.content_hash
            ) THEN
                RAISE EXCEPTION 'referenced contents cannot be deleted';
            END IF;
            RETURN OLD;
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_contents_immutable
        BEFORE UPDATE OR DELETE ON contents
        FOR EACH ROW EXECUTE FUNCTION contents_immutable();
        """
    )
    op.execute(
        f"""
        CREATE OR REPLACE FUNCTION source_versions_immutable() RETURNS trigger AS $$
        BEGIN
            IF TG_OP = 'UPDATE' THEN
                RAISE EXCEPTION 'source_versions rows are immutable';
            END IF;
            IF coalesce(current_setting('scout.allow_version_delete', true), '') <> 'on' THEN
                RAISE EXCEPTION 'source_versions rows can only be deleted by source cleanup';
            END IF;
            IF coalesce(current_setting('scout.cleanup_source_id', true), '')
               <> OLD.source_id::text THEN
                RAISE EXCEPTION 'source_versions cleanup source does not match';
            END IF;
            IF EXISTS (
                SELECT 1
                FROM sources s
                JOIN workspaces w ON w.id = s.workspace_id
                WHERE s.id = OLD.source_id
                  AND s.workspace_id = OLD.workspace_id
                  AND s.deleted_at IS NOT NULL
                  AND s.current_version_id IS NULL
                  AND w.id::text <> '{DEMO_ID}'
                  AND w.template <> 'demo'
            ) THEN
                RETURN OLD;
            END IF;
            RAISE EXCEPTION
                'source_versions can only be deleted by personal source cleanup';
        END;
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_source_versions_immutable
        BEFORE UPDATE OR DELETE ON source_versions
        FOR EACH ROW EXECUTE FUNCTION source_versions_immutable();
        """
    )


def _drop_triggers() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_source_versions_immutable ON source_versions")
    op.execute("DROP FUNCTION IF EXISTS source_versions_immutable()")
    op.execute("DROP TRIGGER IF EXISTS trg_contents_immutable ON contents")
    op.execute("DROP FUNCTION IF EXISTS contents_immutable()")


def _create_legacy_demo_documents() -> None:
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


def upgrade() -> None:
    conn = op.get_bind()
    conn.execute(sa.text("LOCK TABLE demo_documents IN ACCESS EXCLUSIVE MODE"))
    _create_workspaces()
    _create_contents()
    _create_sources()
    _create_source_versions()
    op.create_foreign_key(
        "fk_sources_current_version_same_source",
        "sources",
        "source_versions",
        ["workspace_id", "id", "current_version_id"],
        ["workspace_id", "source_id", "id"],
        ondelete="RESTRICT",
    )
    _create_triggers()

    legacy_rows = (
        conn.execute(
            sa.text(
                "SELECT id, source_id, slug, kind, revision, title, content, content_hash, "
                "metadata, corpus_revision, synthetic, origin FROM demo_documents ORDER BY id"
            )
        )
        .mappings()
        .all()
    )
    expected = load_corpus()
    actual_docs: list[CorpusDocument] = []
    for row in legacy_rows:
        metadata: Any = row["metadata"]
        kind = cast(DocumentKind, row["kind"])
        actual_docs.append(
            CorpusDocument(
                id=row["id"],
                source_id=row["source_id"],
                slug=row["slug"],
                kind=kind,
                revision=row["revision"],
                title=row["title"],
                content=row["content"],
                content_hash=row["content_hash"],
                metadata=metadata,
                corpus_revision=row["corpus_revision"],
                synthetic=row["synthetic"],
                origin=row["origin"],
            )
        )
    if actual_docs:
        audit = audit_corpus(actual_docs, expected)
        if not audit.ok:
            raise RuntimeError("Corrupted S01 demo corpus cannot be migrated to S02")

    now = _now()
    conn.execute(
        sa.text(
            "INSERT INTO workspaces (id, owner_id, title, template, created_at, updated_at) "
            "VALUES (:id, :owner, :title, 'demo', :now, :now)"
        ),
        {"id": DEMO_ID, "owner": OWNER_ID, "title": DEMO_TITLE, "now": now},
    )

    if actual_docs:
        contents: dict[str, str] = {}
        for doc in actual_docs:
            contents[doc.content_hash] = doc.content
        conn.execute(
            sa.text(
                "INSERT INTO contents (workspace_id, content_hash, normalized_text, created_at) "
                "VALUES (:workspace_id, :content_hash, :normalized_text, :created_at)"
            ),
            [
                {
                    "workspace_id": DEMO_ID,
                    "content_hash": content_hash,
                    "normalized_text": text,
                    "created_at": now,
                }
                for content_hash, text in sorted(contents.items())
            ],
        )
        latest_by_source: dict[Any, CorpusDocument] = {}
        for doc in actual_docs:
            current = latest_by_source.get(doc.source_id)
            if current is None or doc.revision > current.revision:
                latest_by_source[doc.source_id] = doc
        conn.execute(
            sa.text(
                "INSERT INTO sources (id, workspace_id, owner_id, kind, title, source_uri, slug, "
                "current_version_id, excluded, archived_at, deleted_at, created_at, updated_at) "
                "VALUES (:id, :workspace_id, :owner_id, :kind, :title, NULL, :slug, NULL, false, "
                "NULL, NULL, :created_at, :updated_at)"
            ),
            [
                {
                    "id": doc.source_id,
                    "workspace_id": DEMO_ID,
                    "owner_id": OWNER_ID,
                    "kind": doc.kind,
                    "title": doc.title,
                    "slug": doc.slug,
                    "created_at": now,
                    "updated_at": now,
                }
                for doc in latest_by_source.values()
            ],
        )
        conn.execute(
            sa.text(
                "INSERT INTO source_versions (id, workspace_id, source_id, content_hash, revision, "
                "title, parser_rev, metadata, corpus_revision, synthetic, origin, created_at) "
                "VALUES (:id, :workspace_id, :source_id, :content_hash, :revision, :title, "
                "'s01-v1', CAST(:metadata AS jsonb), :corpus_revision, :synthetic, :origin, "
                ":created_at)"
            ),
            [
                {
                    "id": doc.id,
                    "workspace_id": DEMO_ID,
                    "source_id": doc.source_id,
                    "content_hash": doc.content_hash,
                    "revision": doc.revision,
                    "title": doc.title,
                    "metadata": json.dumps(doc.metadata, ensure_ascii=False),
                    "corpus_revision": doc.corpus_revision,
                    "synthetic": doc.synthetic,
                    "origin": doc.origin,
                    "created_at": now,
                }
                for doc in actual_docs
            ],
        )
        conn.execute(
            sa.text(
                "UPDATE sources SET current_version_id = :version_id "
                "WHERE id = :source_id AND workspace_id = :workspace_id"
            ),
            [
                {
                    "version_id": doc.id,
                    "source_id": doc.source_id,
                    "workspace_id": DEMO_ID,
                }
                for doc in latest_by_source.values()
            ],
        )
        counts = (
            conn.execute(
                sa.text(
                    "SELECT (SELECT count(*) FROM contents WHERE workspace_id = :ws) AS contents, "
                    "(SELECT count(*) FROM sources WHERE workspace_id = :ws) AS sources, "
                    "(SELECT count(*) FROM source_versions WHERE workspace_id = :ws) AS versions"
                ),
                {"ws": DEMO_ID},
            )
            .mappings()
            .one()
        )
        if (counts["contents"], counts["sources"], counts["versions"]) != (44, 40, 45):
            raise RuntimeError("S02 demo backfill count verification failed")

    op.execute("DROP TRIGGER IF EXISTS trg_demo_documents_immutable ON demo_documents")
    op.execute("DROP FUNCTION IF EXISTS demo_documents_immutable()")
    op.drop_table("demo_documents")


def downgrade() -> None:
    conn = op.get_bind()
    conn.execute(
        sa.text(
            "LOCK TABLE workspaces, sources, source_versions, contents IN ACCESS EXCLUSIVE MODE"
        )
    )
    has_personal = conn.execute(
        sa.text(
            """
            SELECT
                EXISTS (
                    SELECT 1 FROM workspaces
                    WHERE id::text <> :demo_id OR template <> 'demo'
                )
                OR EXISTS (
                    SELECT 1 FROM contents WHERE workspace_id::text <> :demo_id
                )
                OR EXISTS (
                    SELECT 1 FROM sources
                    WHERE workspace_id::text <> :demo_id
                       OR owner_id::text <> :owner_id
                       OR deleted_at IS NOT NULL
                       OR excluded
                       OR archived_at IS NOT NULL
                       OR slug IS NULL
                )
                OR EXISTS (
                    SELECT 1 FROM source_versions
                    WHERE workspace_id::text <> :demo_id
                       OR synthetic IS NOT TRUE
                       OR origin <> 'synthetic'
                       OR parser_rev <> 's01-v1'
                )
            """
        ),
        {"demo_id": DEMO_ID, "owner_id": OWNER_ID},
    ).scalar_one()
    if has_personal:
        raise RuntimeError(
            "Refusing to downgrade S02 to S01 while personal or non-demo workspace data exists"
        )

    _create_legacy_demo_documents()
    conn.execute(
        sa.text(
            """
            INSERT INTO demo_documents (id, source_id, slug, kind, revision, title, content,
                content_hash, metadata, corpus_revision, synthetic, origin)
            SELECT v.id, v.source_id, s.slug, s.kind, v.revision, v.title, c.normalized_text,
                v.content_hash, v.metadata, v.corpus_revision, v.synthetic, v.origin
            FROM source_versions v
            JOIN sources s ON s.workspace_id = v.workspace_id AND s.id = v.source_id
            JOIN contents c ON c.workspace_id = v.workspace_id AND c.content_hash = v.content_hash
            WHERE v.workspace_id::text = :demo_id
            """
        ),
        {"demo_id": DEMO_ID},
    )

    _drop_triggers()
    op.drop_constraint("fk_sources_current_version_same_source", "sources", type_="foreignkey")
    op.drop_index("ix_source_versions_workspace_source", table_name="source_versions")
    op.drop_table("source_versions")
    op.drop_index("ix_sources_owner_id", table_name="sources")
    op.drop_index("ix_sources_workspace_deleted", table_name="sources")
    op.drop_index("ix_sources_workspace_kind", table_name="sources")
    op.drop_index("uq_sources_workspace_slug", table_name="sources")
    op.drop_table("sources")
    op.drop_table("contents")
    op.drop_index("ix_workspaces_owner_id", table_name="workspaces")
    op.drop_table("workspaces")
