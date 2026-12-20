import argparse
import asyncio
import json
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from scout import CORPUS_REVISION
from scout.config import Settings
from scout.corpus.generator import (
    CorpusDocument,
    compute_counts,
    corpus_digest,
    load_corpus,
)
from scout.corpus.ids import DEMO_WORKSPACE_ID, DEMO_WORKSPACE_TITLE, LOCAL_OWNER_ID
from scout.db import build_engine, consistent_read_transaction
from scout.demo_state import DemoAudit, audit_demo_state
from scout.models import Content, Source, SourceVersion, Workspace

SEED_LOCK_KEY = 728190451


class _CorpusMismatch(Exception):
    def __init__(self, audit: DemoAudit) -> None:
        super().__init__("corpus_mismatch")
        self.audit = audit


def _now() -> datetime:
    return datetime.now(UTC)


def _audit_details(audit: DemoAudit) -> dict[str, Any]:
    return {
        "integrity": audit.integrity,
        "expected_digest": audit.expected_digest,
        "actual_digest": audit.actual_digest,
        "missing": audit.missing,
        "unexpected": audit.unexpected,
        "problems": audit.problems,
    }


def _base_result(expected: list[CorpusDocument]) -> dict[str, Any]:
    counts = compute_counts(expected)
    digest = corpus_digest(expected)
    return {
        "corpus_revision": CORPUS_REVISION,
        "counts": counts.as_dict(),
        "content_hashes": counts.content_hashes,
        "corpus_digest": digest,
        "expected_digest": digest,
    }


def _latest_by_source(expected: list[CorpusDocument]) -> dict[UUID, CorpusDocument]:
    latest: dict[UUID, CorpusDocument] = {}
    for doc in expected:
        current = latest.get(doc.source_id)
        if current is None or doc.revision > current.revision:
            latest[doc.source_id] = doc
    return latest


async def _insert_demo_corpus(session: AsyncSession, expected: list[CorpusDocument]) -> None:
    now = _now()
    workspace = await session.get(Workspace, DEMO_WORKSPACE_ID)
    if workspace is None:
        session.add(
            Workspace(
                id=DEMO_WORKSPACE_ID,
                owner_id=LOCAL_OWNER_ID,
                title=DEMO_WORKSPACE_TITLE,
                template="demo",
                created_at=now,
                updated_at=now,
            )
        )
        await session.flush()

    contents: dict[str, str] = {}
    for doc in expected:
        contents[doc.content_hash] = doc.content
    session.add_all(
        [
            Content(
                workspace_id=DEMO_WORKSPACE_ID,
                content_hash=content_hash,
                normalized_text=normalized_text,
                created_at=now,
            )
            for content_hash, normalized_text in sorted(contents.items())
        ]
    )
    await session.flush()

    latest = _latest_by_source(expected)
    session.add_all(
        [
            Source(
                id=doc.source_id,
                workspace_id=DEMO_WORKSPACE_ID,
                owner_id=LOCAL_OWNER_ID,
                kind=doc.kind,
                title=doc.title,
                source_uri=None,
                slug=doc.slug,
                current_version_id=None,
                excluded=False,
                archived_at=None,
                deleted_at=None,
                created_at=now,
                updated_at=now,
            )
            for doc in latest.values()
        ]
    )
    await session.flush()

    session.add_all(
        [
            SourceVersion(
                id=doc.id,
                workspace_id=DEMO_WORKSPACE_ID,
                source_id=doc.source_id,
                content_hash=doc.content_hash,
                revision=doc.revision,
                title=doc.title,
                parser_rev="s01-v1",
                doc_metadata=dict(doc.metadata),
                corpus_revision=doc.corpus_revision,
                synthetic=True,
                origin="synthetic",
                created_at=now,
            )
            for doc in expected
        ]
    )
    await session.flush()

    source_rows = {
        row.id: row
        for row in (
            await session.execute(select(Source).where(Source.workspace_id == DEMO_WORKSPACE_ID))
        )
        .scalars()
        .all()
    }
    for source_id, doc in latest.items():
        source_rows[source_id].current_version_id = doc.id
    await session.flush()


async def seed_database(database_url: str) -> dict[str, Any]:
    expected = load_corpus()
    base = _base_result(expected)
    engine = build_engine(database_url)
    try:
        async with AsyncSession(engine, expire_on_commit=False) as session:
            try:
                async with session.begin():
                    await session.execute(
                        text("SELECT pg_advisory_xact_lock(:key)"),
                        {"key": SEED_LOCK_KEY},
                    )
                    audit = await audit_demo_state(session)
                    if audit.integrity == "ok":
                        return {
                            **base,
                            "ok": True,
                            "inserted": 0,
                            "updated": 0,
                            "unchanged": len(expected),
                            "audit": _audit_details(audit),
                        }
                    if audit.integrity == "empty":
                        await _insert_demo_corpus(session, expected)
                        verified = await audit_demo_state(session)
                        if not verified.ok:
                            raise RuntimeError("Demo seed verification failed after insert")
                        return {
                            **base,
                            "ok": True,
                            "inserted": len(expected),
                            "updated": 0,
                            "unchanged": 0,
                            "audit": {
                                "integrity": "ok",
                                "actual_digest": base["corpus_digest"],
                            },
                        }
                    raise _CorpusMismatch(audit)
            except _CorpusMismatch as exc:
                return {
                    **base,
                    "ok": False,
                    "error": "corpus_mismatch",
                    "message": "Stored demo corpus does not match the expected immutable corpus.",
                    "inserted": 0,
                    "updated": 0,
                    "unchanged": 0,
                    "audit": _audit_details(exc.audit),
                }
            except Exception as exc:
                return {
                    **base,
                    "ok": False,
                    "error": "seed_failed",
                    "message": "Seed transaction failed and was rolled back.",
                    "details": {"error_type": type(exc).__name__},
                    "inserted": 0,
                    "updated": 0,
                    "unchanged": 0,
                }
    finally:
        await engine.dispose()


async def _check_database_session(
    session: AsyncSession,
    expected: list[CorpusDocument],
) -> dict[str, Any]:
    async with consistent_read_transaction(session):
        audit = await audit_demo_state(session)
    return {
        "ok": audit.ok,
        "corpus_revision": CORPUS_REVISION,
        "integrity": audit.integrity,
        "counts": audit.counts.as_dict(),
        "content_hashes": audit.counts.content_hashes,
        "corpus_digest": corpus_digest(expected),
        "expected_digest": audit.expected_digest,
        "actual_digest": audit.actual_digest,
        "missing": audit.missing,
        "unexpected": audit.unexpected,
        "problems": audit.problems,
    }


async def check_database(database_url: str) -> dict[str, Any]:
    expected = load_corpus()
    engine = build_engine(database_url)
    try:
        async with AsyncSession(engine, expire_on_commit=False) as session:
            return await _check_database_session(session, expected)
    finally:
        await engine.dispose()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m scout.seed")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)
    try:
        settings = Settings()
        if args.check:
            result = asyncio.run(check_database(settings.database_url))
        else:
            result = asyncio.run(seed_database(settings.database_url))
    except Exception as exc:
        result = {
            "ok": False,
            "error": "seed_command_failed",
            "message": "Seed command failed before completion.",
            "details": {"error_type": type(exc).__name__},
        }
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    if result.get("ok") is True:
        return 0
    if result.get("error") == "corpus_mismatch":
        return 2
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
