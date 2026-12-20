import json
from importlib import resources
from uuid import UUID

from pydantic import BaseModel, Field

from scout.corpus.generator import CorpusDocument, audit_corpus
from scout.corpus.text import normalize_text

FIXTURE_REVISION = "s01-fixtures-v1"
FIXTURE_FILE = "prerecorded_answers.v1.json"


class FixtureCitation(BaseModel):
    version_id: UUID
    source_id: UUID
    revision: int
    content_hash: str
    quote: str
    char_start: int
    char_end: int


class FixtureClaim(BaseModel):
    claim: str
    status: str
    citation_version_ids: list[UUID] = Field(default_factory=list)


class FixtureEntry(BaseModel):
    id: str
    questions: list[str] = Field(min_length=1)
    outcome: str
    answer: str
    claims: list[FixtureClaim]
    citations: list[FixtureCitation] = Field(min_length=1)
    missing_evidence: list[str]


class FixtureBundle(BaseModel):
    fixture_revision: str
    corpus_revision: str
    entries: list[FixtureEntry]


def load_fixture_bundle() -> FixtureBundle:
    raw = (
        resources.files("scout.corpus")
        .joinpath("data")
        .joinpath(FIXTURE_FILE)
        .read_text(encoding="utf-8")
    )
    bundle = FixtureBundle.model_validate(json.loads(raw))
    if bundle.fixture_revision != FIXTURE_REVISION:
        raise ValueError("Fixture revision mismatch")
    return bundle


def normalize_question(text: str) -> str:
    return " ".join(normalize_text(text).split()).casefold()


def find_fixture(bundle: FixtureBundle, question: str) -> FixtureEntry | None:
    wanted = normalize_question(question)
    for entry in bundle.entries:
        if any(normalize_question(candidate) == wanted for candidate in entry.questions):
            return entry
    return None


def validate_fixture(
    bundle: FixtureBundle,
    entry: FixtureEntry,
    actual: list[CorpusDocument],
    expected: list[CorpusDocument],
) -> list[str]:
    problems: list[str] = []
    audit = audit_corpus(actual, expected)
    if not audit.ok:
        problems.append("corpus_audit_failed")
    if bundle.fixture_revision != FIXTURE_REVISION:
        problems.append("fixture_revision_mismatch")
    if bundle.corpus_revision != entry_corpus_revision(expected):
        problems.append("fixture_corpus_revision_mismatch")
    by_id = {doc.id: doc for doc in actual}
    for citation in entry.citations:
        doc = by_id.get(citation.version_id)
        if doc is None:
            problems.append(f"citation_document_missing:{citation.version_id}")
            continue
        if citation.source_id != doc.source_id:
            problems.append(f"citation_source_mismatch:{citation.version_id}")
        if citation.revision != doc.revision:
            problems.append(f"citation_revision_mismatch:{citation.version_id}")
        if doc.corpus_revision != bundle.corpus_revision:
            problems.append(f"citation_corpus_revision_mismatch:{citation.version_id}")
        if citation.content_hash != doc.content_hash:
            problems.append(f"citation_content_hash_mismatch:{citation.version_id}")
        if not citation.quote or not citation.quote.strip():
            problems.append(f"citation_quote_empty:{citation.version_id}")
            continue
        if not (0 <= citation.char_start < citation.char_end <= len(doc.content)):
            problems.append(f"citation_bounds_invalid:{citation.version_id}")
            continue
        if doc.content[citation.char_start : citation.char_end] != citation.quote:
            problems.append(f"citation_quote_mismatch:{citation.version_id}")
    return problems


def entry_corpus_revision(expected: list[CorpusDocument]) -> str:
    if not expected:
        return ""
    revisions = {doc.corpus_revision for doc in expected}
    if len(revisions) != 1:
        return ""
    return next(iter(revisions))
