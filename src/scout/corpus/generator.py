import hashlib
import json
from collections import Counter
from dataclasses import dataclass
from importlib import resources
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel

from scout import CORPUS_REVISION
from scout.corpus.ids import source_id_for, version_id_for
from scout.corpus.text import content_hash, normalize_text

DocumentKind = Literal["vacancy", "resume", "project", "course", "note"]
KINDS: tuple[DocumentKind, ...] = ("vacancy", "resume", "project", "course", "note")
DIGEST_SCHEMA_REVISION = "s01-digest-v1"
DATA_FILES: tuple[str, ...] = ("vacancies.json", "profile.json", "notes.json")


class RawDocument(BaseModel):
    slug: str
    title: str
    content: str
    revision: int = 1
    metadata: dict[str, Any]


class RawFile(BaseModel):
    corpus_revision: str
    documents: list[RawDocument]


@dataclass(frozen=True, slots=True)
class CorpusDocument:
    id: UUID
    source_id: UUID
    slug: str
    kind: DocumentKind
    revision: int
    title: str
    content: str
    content_hash: str
    metadata: Any
    corpus_revision: str = CORPUS_REVISION
    synthetic: bool = True
    origin: str = "synthetic"


@dataclass(frozen=True, slots=True)
class CorpusCounts:
    total: int
    sources: int
    content_hashes: int
    by_kind: dict[str, int]

    def as_dict(self) -> dict[str, Any]:
        return {
            "total": self.total,
            "sources": self.sources,
            "content_hashes": self.content_hashes,
            "by_kind": dict(self.by_kind),
        }


@dataclass(frozen=True, slots=True)
class CorpusAudit:
    ok: bool
    integrity: Literal["ok", "empty", "mismatch"]
    expected_digest: str
    actual_digest: str | None
    counts: CorpusCounts
    missing: list[str]
    unexpected: list[str]
    problems: list[str]


def _resolve_kind(filename: str, entry: RawDocument) -> DocumentKind:
    if filename == "vacancies.json":
        return "vacancy"
    if filename == "notes.json":
        return "note"
    evidence_type = entry.metadata.get("evidence_type")
    if evidence_type == "resume":
        return "resume"
    if evidence_type == "coursework":
        return "course"
    if evidence_type == "personal_project":
        return "project"
    raise ValueError(f"Unsupported profile evidence_type in {filename}")


def load_corpus() -> list[CorpusDocument]:
    docs: list[CorpusDocument] = []
    package = resources.files("scout.corpus").joinpath("data")
    for filename in DATA_FILES:
        raw_text = package.joinpath(filename).read_text(encoding="utf-8")
        parsed = RawFile.model_validate(json.loads(raw_text))
        if parsed.corpus_revision != CORPUS_REVISION:
            raise ValueError(f"Corpus revision mismatch in {filename}")
        for entry in parsed.documents:
            kind = _resolve_kind(filename, entry)
            normalized = normalize_text(entry.content)
            docs.append(
                CorpusDocument(
                    id=version_id_for(entry.slug, entry.revision),
                    source_id=source_id_for(entry.slug),
                    slug=entry.slug,
                    kind=kind,
                    revision=entry.revision,
                    title=entry.title,
                    content=normalized,
                    content_hash=content_hash(normalized),
                    metadata=dict(entry.metadata),
                )
            )
    return sorted(docs, key=lambda item: str(item.id))


def _reject_floats(value: Any) -> None:
    if isinstance(value, float):
        raise ValueError("Floating point values are not allowed in canonical JSON")
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                raise ValueError("Canonical JSON object keys must be strings")
            _reject_floats(item)
    elif isinstance(value, list):
        for item in value:
            _reject_floats(item)


def canonical_json(payload: Any) -> str:
    _reject_floats(payload)
    return json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def digest_document(doc: CorpusDocument) -> dict[str, Any]:
    return {
        "id": str(doc.id),
        "source_id": str(doc.source_id),
        "slug": doc.slug,
        "kind": doc.kind,
        "revision": doc.revision,
        "title": doc.title,
        "content_hash": doc.content_hash,
        "metadata": doc.metadata,
        "corpus_revision": doc.corpus_revision,
        "synthetic": doc.synthetic,
        "origin": doc.origin,
    }


def corpus_digest(docs: list[CorpusDocument]) -> str:
    ordered = sorted(docs, key=lambda item: str(item.id))
    payload = {
        "schema_revision": DIGEST_SCHEMA_REVISION,
        "corpus_revision": CORPUS_REVISION,
        "documents": [digest_document(doc) for doc in ordered],
    }
    encoded = canonical_json(payload).encode("utf-8")
    return "sha256:" + hashlib.sha256(encoded).hexdigest()


def compute_counts(docs: list[CorpusDocument]) -> CorpusCounts:
    by_kind = Counter(doc.kind for doc in docs)
    return CorpusCounts(
        total=len(docs),
        sources=len({doc.source_id for doc in docs}),
        content_hashes=len({doc.content_hash for doc in docs}),
        by_kind={kind: by_kind.get(kind, 0) for kind in KINDS},
    )


def audit_corpus(
    actual: list[CorpusDocument],
    expected: list[CorpusDocument],
) -> CorpusAudit:
    expected_by_id = {doc.id: doc for doc in expected}
    actual_by_id = {doc.id: doc for doc in actual}
    expected_ids = set(expected_by_id)
    actual_ids = set(actual_by_id)
    missing = sorted(str(item) for item in expected_ids - actual_ids)
    unexpected = sorted(str(item) for item in actual_ids - expected_ids)
    expected_digest = corpus_digest(expected)

    problems: list[str] = []
    if len(actual_by_id) != len(actual):
        problems.append("duplicate_ids")
    for doc_id in sorted(expected_ids & actual_ids, key=str):
        expected_doc = expected_by_id[doc_id]
        actual_doc = actual_by_id[doc_id]
        recomputed_normalized = normalize_text(actual_doc.content)
        if recomputed_normalized != actual_doc.content:
            problems.append(f"not_normalized:{actual_doc.slug}")
        if content_hash(recomputed_normalized) != actual_doc.content_hash:
            problems.append(f"content_hash_mismatch:{actual_doc.slug}")
        if not isinstance(actual_doc.metadata, dict):
            problems.append(f"metadata_type_invalid:{actual_doc.slug}")
        for field in (
            "source_id",
            "slug",
            "kind",
            "revision",
            "title",
            "content",
            "content_hash",
            "metadata",
            "corpus_revision",
            "synthetic",
            "origin",
        ):
            value_actual = getattr(actual_doc, field)
            value_expected = getattr(expected_doc, field)
            if value_actual != value_expected:
                problems.append(f"{field}_mismatch:{expected_doc.slug}")

    actual_digest: str | None = None
    if actual:
        try:
            actual_digest = corpus_digest(actual)
        except (TypeError, ValueError):
            actual_digest = None
            problems.append("actual_digest_uncomputable")
    if not actual:
        integrity: Literal["ok", "empty", "mismatch"] = "empty"
    elif not problems and not missing and not unexpected and actual_digest == expected_digest:
        integrity = "ok"
    else:
        integrity = "mismatch"

    return CorpusAudit(
        ok=integrity == "ok",
        integrity=integrity,
        expected_digest=expected_digest,
        actual_digest=actual_digest,
        counts=compute_counts(actual),
        missing=missing,
        unexpected=unexpected,
        problems=problems,
    )
