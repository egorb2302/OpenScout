from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field, field_validator

from scout.corpus.fixtures import FixtureCitation, FixtureClaim
from scout.corpus.generator import DocumentKind
from scout.corpus.text import normalize_text

Mode = Literal["demo", "live"]
Integrity = Literal["ok", "empty", "mismatch"]


class DocumentOut(BaseModel):
    id: UUID
    source_id: UUID
    slug: str
    kind: DocumentKind
    revision: int
    title: str
    content: str
    content_hash: str
    metadata: dict[str, Any]
    corpus_revision: str
    synthetic: bool = True
    origin: Literal["synthetic"] = "synthetic"


class CorpusCountsOut(BaseModel):
    total: int
    sources: int
    content_hashes: int
    by_kind: dict[str, int]


class CorpusSummaryOut(BaseModel):
    corpus_revision: str
    synthetic: Literal[True] = True
    origin: Literal["synthetic"] = "synthetic"
    seeded: bool
    integrity: Integrity
    counts: CorpusCountsOut
    expected_digest: str
    actual_digest: str | None


class PaginationOut(BaseModel):
    limit: int
    offset: int
    total: int


class CorpusListOut(CorpusSummaryOut):
    items: list[DocumentOut]
    pagination: PaginationOut


class RuntimeOut(BaseModel):
    active_demo_pulls: int
    pull_started_count: int


class MetaOut(BaseModel):
    mode: Mode
    spec_revision: str
    corpus_revision: str
    demo_available: bool
    live_available: Literal[False] = False
    model_available: Literal[False] = False
    corpus: CorpusSummaryOut
    runtime: RuntimeOut


class LiveOut(BaseModel):
    status: Literal["live"] = "live"
    mode: Mode


class ReadyOut(BaseModel):
    status: Literal["ready"] = "ready"
    mode: Mode
    checks: dict[str, str]


class PullOut(BaseModel):
    synthetic: Literal[True] = True
    origin: Literal["synthetic"] = "synthetic"
    corpus_revision: str
    source_id: UUID
    version_id: UUID
    revision: int
    content_hash: str
    delay_ms: int
    elapsed_ms: float
    unchanged: bool


class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    space_id: None = None

    @field_validator("question")
    @classmethod
    def question_must_not_be_blank(cls, value: str) -> str:
        if not normalize_text(value).strip():
            raise ValueError("Question must not be blank")
        return value


class AskOut(BaseModel):
    synthetic: Literal[True] = True
    simulated: Literal[True] = True
    origin: Literal["prerecorded"] = "prerecorded"
    model_usage: None = None
    fixture_revision: str
    corpus_revision: str
    fixture_id: str
    outcome: str
    answer: str
    claims: list[FixtureClaim]
    citations: list[FixtureCitation]
    missing_evidence: list[str]
