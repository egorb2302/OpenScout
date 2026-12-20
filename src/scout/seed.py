import argparse
import asyncio
import json
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from scout import CORPUS_REVISION
from scout.config import Settings
from scout.corpus.generator import (
    CorpusAudit,
    CorpusDocument,
    audit_corpus,
    compute_counts,
    corpus_digest,
    load_corpus,
)
from scout.db import build_engine
from scout.models import DemoDocument, document_from_row

SEED_LOCK_KEY = 728190451


class _CorpusMismatch(Exception):
    def __init__(self, audit: CorpusAudit) -> None:
        super().__init__("corpus_mismatch")
        self.audit = audit


def _audit_details(audit: CorpusAudit) -> dict[str, Any]:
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
    return {
        "corpus_revision": CORPUS_REVISION,
        "counts": counts.as_dict(),
        "content_hashes": counts.content_hashes,
        "corpus_digest": corpus_digest(expected),
        "expected_digest": corpus_digest(expected),
    }


async def _load_rows(session: AsyncSession) -> list[DemoDocument]:
    result = await session.execute(select(DemoDocument).order_by(DemoDocument.id))
    return list(result.scalars().all())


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
                    rows = await _load_rows(session)
                    actual = [document_from_row(row) for row in rows]
                    audit = audit_corpus(actual, expected)
                    if not rows:
                        session.add_all(
                            [DemoDocument.from_corpus_document(doc) for doc in expected]
                        )
                        await session.flush()
                        return {
                            **base,
                            "ok": True,
                            "inserted": len(expected),
                            "updated": 0,
                            "unchanged": 0,
                            "audit": {"integrity": "ok", "actual_digest": base["corpus_digest"]},
                        }
                    if audit.ok:
                        return {
                            **base,
                            "ok": True,
                            "inserted": 0,
                            "updated": 0,
                            "unchanged": len(rows),
                            "audit": _audit_details(audit),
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


async def check_database(database_url: str) -> dict[str, Any]:
    expected = load_corpus()
    engine = build_engine(database_url)
    try:
        async with AsyncSession(engine, expire_on_commit=False) as session:
            rows = await _load_rows(session)
            actual = [document_from_row(row) for row in rows]
            audit = audit_corpus(actual, expected)
            counts = compute_counts(actual)
            return {
                "ok": audit.ok,
                "corpus_revision": CORPUS_REVISION,
                "integrity": audit.integrity,
                "counts": counts.as_dict(),
                "content_hashes": counts.content_hashes,
                "corpus_digest": corpus_digest(expected),
                "expected_digest": audit.expected_digest,
                "actual_digest": audit.actual_digest,
                "missing": audit.missing,
                "unexpected": audit.unexpected,
                "problems": audit.problems,
            }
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
