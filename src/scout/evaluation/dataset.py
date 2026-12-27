import hashlib
import json
import re
from dataclasses import dataclass
from importlib import resources
from pathlib import Path
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from scout import CORPUS_REVISION
from scout.corpus.fixtures import load_fixture_bundle, normalize_question
from scout.corpus.generator import CorpusDocument, load_corpus
from scout.corpus.generator import corpus_digest as compute_corpus_digest
from scout.lexical import analyze_text, query_term_details
from scout.limits import (
    MAX_EVALUATION_DATASET_BYTES,
    MAX_EVALUATION_QUESTIONS,
    MAX_EVALUATION_REFERENCE_SPANS,
    ensure_text_clean,
)
from scout.rag import reference_draft

from .errors import EvaluationError
from .ids import QUESTION_ID_RE, SPAN_ID_RE, evaluation_source_id, evaluation_version_id

DATASET_FILE = "eval_dataset.v1.json"
SCHEMA_REVISION = "scout-eval-dataset-v1"
DATASET_REVISION = "s08-eval-v1"
DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")


class ReferenceSpanModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    span_id: str = Field(min_length=1, max_length=32)
    source_slug: str = Field(min_length=1, max_length=200)
    revision: int = Field(ge=1)
    quote: str = Field(min_length=1, max_length=1000)
    char_start: int = Field(ge=0)
    char_end: int = Field(gt=0)

    @field_validator("span_id")
    @classmethod
    def validate_span_id(cls, value: str) -> str:
        if not SPAN_ID_RE.fullmatch(value):
            raise ValueError("Invalid span id")
        return value

    @field_validator("source_slug")
    @classmethod
    def validate_slug(cls, value: str) -> str:
        if not value.strip() or len(value) > 200:
            raise ValueError("Invalid source slug")
        return value

    @field_validator("quote")
    @classmethod
    def validate_quote(cls, value: str) -> str:
        ensure_text_clean(value)
        if not value.strip():
            raise ValueError("Blank quote")
        return value

    @model_validator(mode="after")
    def validate_span(self) -> "ReferenceSpanModel":
        if self.char_end <= self.char_start:
            raise ValueError("Empty reference span")
        if self.char_end - self.char_start != len(self.quote):
            raise ValueError("Reference span length mismatch")
        return self


class EvaluationQuestionModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    id: str = Field(min_length=1, max_length=64)
    question: str = Field(min_length=1, max_length=1000)
    language: Literal["en", "ru"]
    split: Literal["dev", "held_out"]
    answerable: bool
    multi_source: bool
    expected_outcome: Literal["answered", "insufficient_evidence"]
    refusal_reason: Literal["not_in_corpus", "unsupported_claim"] | None = None
    reference_spans: list[ReferenceSpanModel] = Field(
        default_factory=list, max_length=MAX_EVALUATION_REFERENCE_SPANS
    )

    @field_validator("id")
    @classmethod
    def validate_id(cls, value: str) -> str:
        if not QUESTION_ID_RE.fullmatch(value):
            raise ValueError("Invalid question id")
        return value

    @field_validator("question")
    @classmethod
    def validate_question(cls, value: str) -> str:
        ensure_text_clean(value)
        if not value.strip():
            raise ValueError("Blank question")
        return value


class EvaluationDatasetModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    schema_revision: Literal["scout-eval-dataset-v1"]
    dataset_revision: str = Field(min_length=1, max_length=100)
    corpus_revision: str = Field(min_length=1, max_length=100)
    corpus_digest: str
    questions: list[EvaluationQuestionModel] = Field(
        default_factory=list, max_length=MAX_EVALUATION_QUESTIONS
    )

    @field_validator("corpus_digest")
    @classmethod
    def validate_digest(cls, value: str) -> str:
        if not DIGEST_RE.fullmatch(value):
            raise ValueError("Invalid corpus digest")
        return value


@dataclass(frozen=True, slots=True)
class ResolvedReference:
    span_id: str
    source_slug: str
    revision: int
    quote: str
    char_start: int
    char_end: int
    source_id: UUID
    version_id: UUID
    content_hash: str


@dataclass(frozen=True, slots=True)
class LoadedQuestion:
    id: str
    question: str
    language: str
    split: str
    answerable: bool
    multi_source: bool
    expected_outcome: str
    refusal_reason: str | None
    reference_spans: tuple[ResolvedReference, ...]


@dataclass(frozen=True, slots=True)
class LoadedDataset:
    schema_revision: str
    dataset_revision: str
    corpus_revision: str
    corpus_digest: str
    basename: str
    sha256: str
    questions: tuple[LoadedQuestion, ...]
    counts: dict[str, int]
    split_counts: dict[str, dict[str, int]]


def _invalid() -> EvaluationError:
    return EvaluationError("evaluation_dataset_invalid")


def _read_dataset_bytes(path: Path | None) -> bytes:
    try:
        if path is None:
            raw = (
                resources.files("scout.evaluation")
                .joinpath("data")
                .joinpath(DATASET_FILE)
                .read_bytes()
            )
            return raw
        if path.stat().st_size > MAX_EVALUATION_DATASET_BYTES:
            raise _invalid()
        raw = path.read_bytes()
        if len(raw) > MAX_EVALUATION_DATASET_BYTES:
            raise _invalid()
        return raw
    except EvaluationError:
        raise
    except (OSError, ValueError):
        raise _invalid() from None


def _counts(
    questions: list[EvaluationQuestionModel],
) -> tuple[dict[str, int], dict[str, dict[str, int]]]:
    def summarize(items: list[EvaluationQuestionModel]) -> dict[str, int]:
        answerable = sum(1 for item in items if item.answerable)
        unanswerable = sum(1 for item in items if not item.answerable)
        multi = sum(1 for item in items if item.multi_source)
        return {
            "questions_total": len(items),
            "answerable_questions": answerable,
            "unanswerable_questions": unanswerable,
            "multi_source_questions": multi,
            "single_source_questions": answerable - multi,
        }

    dev = [item for item in questions if item.split == "dev"]
    held_out = [item for item in questions if item.split == "held_out"]
    dev_counts = summarize(dev)
    held_counts = summarize(held_out)
    total = summarize(questions)
    counts = {
        "questions_total": total["questions_total"],
        "answerable_questions": total["answerable_questions"],
        "unanswerable_questions": total["unanswerable_questions"],
        "multi_source_questions": total["multi_source_questions"],
        "single_source_questions": total["single_source_questions"],
        "dev_questions": dev_counts["questions_total"],
        "held_out_questions": held_counts["questions_total"],
    }
    return counts, {"dev": dev_counts, "held_out": held_counts}


def _validate_semantics(
    model: EvaluationDatasetModel,
) -> tuple[tuple[LoadedQuestion, ...], dict[str, int], dict[str, dict[str, int]]]:
    if model.schema_revision != SCHEMA_REVISION:
        raise _invalid()
    if model.corpus_revision != CORPUS_REVISION:
        raise _invalid()
    corpus_docs = load_corpus()
    expected_digest = compute_corpus_digest(corpus_docs)
    if model.corpus_digest != expected_digest:
        raise _invalid()
    if not model.questions:
        raise _invalid()
    latest_docs: dict[str, CorpusDocument] = {}
    for doc in corpus_docs:
        current = latest_docs.get(doc.slug)
        if current is None or doc.revision > current.revision:
            latest_docs[doc.slug] = doc
    corpus_tokens: set[str] = set()
    for doc in corpus_docs:
        lexical_spans, _ = analyze_text(doc.content)
        for lexical_span in lexical_spans:
            corpus_tokens.update(lexical_span.expanded)
    fixture_questions = {
        normalize_question(candidate)
        for entry in load_fixture_bundle().entries
        for candidate in entry.questions
    }
    seen_ids: set[str] = set()
    seen_questions: set[str] = set()
    loaded: list[LoadedQuestion] = []
    for item in model.questions:
        if item.id in seen_ids:
            raise _invalid()
        seen_ids.add(item.id)
        normalized = normalize_question(item.question)
        if not normalized or normalized in seen_questions or normalized in fixture_questions:
            raise _invalid()
        seen_questions.add(normalized)
        if item.answerable != (item.expected_outcome == "answered"):
            raise _invalid()
        if item.answerable:
            if item.refusal_reason is not None or not item.reference_spans:
                raise _invalid()
        else:
            if item.expected_outcome != "insufficient_evidence" or item.refusal_reason is None:
                raise _invalid()
            if item.reference_spans or item.multi_source:
                raise _invalid()
            details, truncated, _ = query_term_details(item.question)
            if truncated or any(token in corpus_tokens for token, _ in details):
                raise _invalid()
            if reference_draft(item.question, ())["outcome"] != "insufficient_evidence":
                raise _invalid()
        span_ids: set[str] = set()
        slugs: set[str] = set()
        resolved: list[ResolvedReference] = []
        for reference_span in item.reference_spans:
            if reference_span.span_id in span_ids:
                raise _invalid()
            span_ids.add(reference_span.span_id)
            reference_doc = latest_docs.get(reference_span.source_slug)
            if reference_doc is None or reference_span.revision != reference_doc.revision:
                raise _invalid()
            if not (
                0
                <= reference_span.char_start
                < reference_span.char_end
                <= len(reference_doc.content)
            ):
                raise _invalid()
            quote = reference_doc.content[reference_span.char_start : reference_span.char_end]
            if quote != reference_span.quote:
                raise _invalid()
            slugs.add(reference_span.source_slug)
            resolved.append(
                ResolvedReference(
                    span_id=reference_span.span_id,
                    source_slug=reference_span.source_slug,
                    revision=reference_span.revision,
                    quote=reference_span.quote,
                    char_start=reference_span.char_start,
                    char_end=reference_span.char_end,
                    source_id=evaluation_source_id(reference_span.source_slug),
                    version_id=evaluation_version_id(
                        reference_span.source_slug, reference_span.revision
                    ),
                    content_hash=reference_doc.content_hash,
                )
            )
        if item.answerable and len(slugs) > 1 and not item.multi_source:
            raise _invalid()
        if item.multi_source and (
            not item.answerable or len(item.reference_spans) < 2 or len(slugs) < 2
        ):
            raise _invalid()
        loaded.append(
            LoadedQuestion(
                id=item.id,
                question=item.question,
                language=item.language,
                split=item.split,
                answerable=item.answerable,
                multi_source=item.multi_source,
                expected_outcome=item.expected_outcome,
                refusal_reason=item.refusal_reason,
                reference_spans=tuple(resolved),
            )
        )
    counts, split_counts = _counts(model.questions)
    total = counts["questions_total"]
    held_out = counts["held_out_questions"]
    unanswerable = counts["unanswerable_questions"]
    multi_source = counts["multi_source_questions"]
    if total < 40 or held_out < 15 or unanswerable < 10 or multi_source < 10:
        raise _invalid()
    if model.dataset_revision == DATASET_REVISION and (
        total != 40
        or counts["dev_questions"] != 25
        or held_out != 15
        or unanswerable != 10
        or multi_source != 10
        or counts["answerable_questions"] != 30
        or split_counts["dev"]["unanswerable_questions"] != 6
        or split_counts["held_out"]["unanswerable_questions"] != 4
        or split_counts["dev"]["multi_source_questions"] != 6
        or split_counts["held_out"]["multi_source_questions"] != 4
    ):
        raise _invalid()
    return tuple(loaded), counts, split_counts


def load_dataset(path: Path | None = None) -> LoadedDataset:
    raw = _read_dataset_bytes(path)
    try:
        decoded = json.loads(raw.decode("utf-8"))
        model = EvaluationDatasetModel.model_validate(decoded)
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError, TypeError, RecursionError):
        raise _invalid() from None
    try:
        questions, counts, split_counts = _validate_semantics(model)
    except EvaluationError:
        raise
    except (ValueError, KeyError, TypeError):
        raise _invalid() from None
    basename = DATASET_FILE if path is None or path.name == DATASET_FILE else "custom-dataset.json"
    revision = model.dataset_revision
    if not re.fullmatch(r"s08-eval-v[0-9]{1,6}", revision):
        revision = "custom"
    return LoadedDataset(
        schema_revision=model.schema_revision,
        dataset_revision=revision,
        corpus_revision=model.corpus_revision,
        corpus_digest=model.corpus_digest,
        basename=basename,
        sha256=hashlib.sha256(raw).hexdigest(),
        questions=questions,
        counts=counts,
        split_counts=split_counts,
    )
