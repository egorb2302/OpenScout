import copy
import hashlib
import json
from pathlib import Path
from typing import Any

import pytest

from scout import CORPUS_REVISION
from scout.corpus.fixtures import load_fixture_bundle
from scout.corpus.generator import load_corpus
from scout.evaluation.dataset import (
    DATASET_FILE,
    DATASET_REVISION,
    SCHEMA_REVISION,
    load_dataset,
)
from scout.evaluation.errors import EvaluationError
from scout.lexical import analyze_text, query_term_details
from scout.rag import reference_draft

GOLDEN_CORPUS_DIGEST = "sha256:26c8a37cc0ffb8d0e838cfeb4ad0833559121d0f4308a2556825ca68251433a8"
DATASET_SHA256 = "a80fb8aec73e4c75f478304e784460cf00bb0cfe2c48f8135e0b878fa662ddf8"


def _raw_dataset() -> dict[str, Any]:
    path = Path("src/scout/evaluation/data") / DATASET_FILE
    return json.loads(path.read_text(encoding="utf-8"))


def _write_dataset(tmp_path: Path, payload: dict[str, Any]) -> Path:
    path = tmp_path / "dataset.json"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


def _answerable(payload: dict[str, Any]) -> dict[str, Any]:
    return next(item for item in payload["questions"] if item["answerable"])


def _unanswerable(payload: dict[str, Any]) -> dict[str, Any]:
    return next(item for item in payload["questions"] if not item["answerable"])


def _multi_source(payload: dict[str, Any]) -> dict[str, Any]:
    return next(item for item in payload["questions"] if item["multi_source"])


def test_custom_metadata_cannot_publish_contacts(tmp_path: Path) -> None:
    raw = _raw_dataset()
    raw["dataset_revision"] = "owner@example.org"
    path = tmp_path / "owner@example.org.json"
    path.write_text(json.dumps(raw), encoding="utf-8")
    dataset = load_dataset(path)
    assert dataset.basename == "custom-dataset.json"
    assert dataset.dataset_revision == "custom"
    for field in ("id", "span_id"):
        payload = copy.deepcopy(raw)
        question = _answerable(payload)
        target = question if field == "id" else question["reference_spans"][0]
        target[field] = "15550101234"
        with pytest.raises(EvaluationError):
            load_dataset(_write_dataset(tmp_path, payload))


def test_bundled_dataset_v1_structure_counts_and_references() -> None:
    loaded = load_dataset()
    assert loaded.schema_revision == SCHEMA_REVISION
    assert loaded.dataset_revision == DATASET_REVISION
    assert loaded.corpus_revision == CORPUS_REVISION == "s01-v1"
    assert loaded.corpus_digest == GOLDEN_CORPUS_DIGEST
    assert loaded.basename == DATASET_FILE
    assert loaded.sha256 == DATASET_SHA256
    assert loaded.counts == {
        "questions_total": 40,
        "answerable_questions": 30,
        "unanswerable_questions": 10,
        "multi_source_questions": 10,
        "single_source_questions": 20,
        "dev_questions": 25,
        "held_out_questions": 15,
    }
    assert loaded.split_counts == {
        "dev": {
            "questions_total": 25,
            "answerable_questions": 19,
            "unanswerable_questions": 6,
            "multi_source_questions": 6,
            "single_source_questions": 13,
        },
        "held_out": {
            "questions_total": 15,
            "answerable_questions": 11,
            "unanswerable_questions": 4,
            "multi_source_questions": 4,
            "single_source_questions": 7,
        },
    }
    assert len({item.id for item in loaded.questions}) == 40
    assert len({item.question.casefold() for item in loaded.questions}) == 40
    assert {item.language for item in loaded.questions} == {"en", "ru"}
    docs = {doc.slug: doc for doc in load_corpus()}
    latest: dict[str, Any] = {}
    for doc in load_corpus():
        current = latest.get(doc.slug)
        if current is None or doc.revision > current.revision:
            latest[doc.slug] = doc
    vocabulary: set[str] = set()
    for doc in load_corpus():
        spans, _ = analyze_text(doc.content)
        for span in spans:
            vocabulary.update(span.expanded)
    fixture_questions = {
        item.casefold() for entry in load_fixture_bundle().entries for item in entry.questions
    }
    for question in loaded.questions:
        assert question.question.casefold() not in fixture_questions
        if not question.answerable:
            assert question.reference_spans == ()
            assert question.expected_outcome == "insufficient_evidence"
            assert question.refusal_reason in {"not_in_corpus", "unsupported_claim"}
            details, _, _ = query_term_details(question.question)
            assert not any(token in vocabulary for token, _ in details)
            assert reference_draft(question.question, ())["outcome"] == "insufficient_evidence"
            continue
        assert question.expected_outcome == "answered"
        assert question.refusal_reason is None
        assert question.reference_spans
        slugs = {reference.source_slug for reference in question.reference_spans}
        if question.multi_source:
            assert len(question.reference_spans) >= 2
            assert len(slugs) >= 2
        else:
            assert len(slugs) == 1
        for reference in question.reference_spans:
            doc = latest[reference.source_slug]
            assert reference.revision == doc.revision
            assert doc.content[reference.char_start : reference.char_end] == reference.quote
            assert reference.content_hash == doc.content_hash
        assert {item.source_slug for item in question.reference_spans} <= set(docs)


def test_dataset_rejects_old_revision_and_bad_span(tmp_path: Path) -> None:
    payload = _raw_dataset()
    question = _answerable(payload)
    span = question["reference_spans"][0]
    span["revision"] = 1 if span["revision"] != 1 else 2
    with pytest.raises(EvaluationError) as error:
        load_dataset(_write_dataset(tmp_path, payload))
    assert error.value.code == "evaluation_dataset_invalid"

    payload = _raw_dataset()
    question = _answerable(payload)
    question["reference_spans"][0]["quote"] = "not the exact quote"
    with pytest.raises(EvaluationError) as error:
        load_dataset(_write_dataset(tmp_path, payload))
    assert error.value.code == "evaluation_dataset_invalid"

    payload = _raw_dataset()
    question = _answerable(payload)
    question["reference_spans"][0]["char_end"] = question["reference_spans"][0]["char_start"]
    with pytest.raises(EvaluationError):
        load_dataset(_write_dataset(tmp_path, payload))


def test_dataset_rejects_schema_extra_wrong_digest_and_missing_fields(tmp_path: Path) -> None:
    payload = _raw_dataset()
    payload["unexpected"] = True
    with pytest.raises(EvaluationError):
        load_dataset(_write_dataset(tmp_path, payload))

    payload = _raw_dataset()
    payload["corpus_digest"] = "sha256:" + "0" * 64
    with pytest.raises(EvaluationError):
        load_dataset(_write_dataset(tmp_path, payload))

    payload = _raw_dataset()
    del payload["corpus_digest"]
    with pytest.raises(EvaluationError):
        load_dataset(_write_dataset(tmp_path, payload))

    payload = _raw_dataset()
    payload["corpus_revision"] = "s02-v1"
    with pytest.raises(EvaluationError):
        load_dataset(_write_dataset(tmp_path, payload))

    with pytest.raises(EvaluationError):
        load_dataset(tmp_path / "missing.json")

    bad = tmp_path / "bad.json"
    bad.write_text("{not-json", encoding="utf-8")
    with pytest.raises(EvaluationError):
        load_dataset(bad)


def test_dataset_rejects_v1_count_and_split_mutations(tmp_path: Path) -> None:
    payload = _raw_dataset()
    payload["questions"][0]["split"] = (
        "held_out" if payload["questions"][0]["split"] == "dev" else "dev"
    )
    with pytest.raises(EvaluationError):
        load_dataset(_write_dataset(tmp_path, payload))

    payload = _raw_dataset()
    payload["questions"].pop()
    with pytest.raises(EvaluationError):
        load_dataset(_write_dataset(tmp_path, payload))


def test_dataset_rejects_unanswerable_corpus_terms_and_fixture_question(tmp_path: Path) -> None:
    payload = _raw_dataset()
    _unanswerable(payload)["question"] = "Which Python vacancy exists?"
    with pytest.raises(EvaluationError):
        load_dataset(_write_dataset(tmp_path, payload))

    payload = _raw_dataset()
    payload["questions"][0]["question"] = load_fixture_bundle().entries[0].questions[0]
    with pytest.raises(EvaluationError):
        load_dataset(_write_dataset(tmp_path, payload))

    payload = _raw_dataset()
    payload["questions"][1]["question"] = payload["questions"][0]["question"]
    with pytest.raises(EvaluationError):
        load_dataset(_write_dataset(tmp_path, payload))


def test_dataset_rejects_multi_source_and_answerability_mutations(tmp_path: Path) -> None:
    payload = _raw_dataset()
    question = _multi_source(payload)
    question["multi_source"] = False
    with pytest.raises(EvaluationError):
        load_dataset(_write_dataset(tmp_path, payload))

    payload = _raw_dataset()
    question = next(
        item for item in payload["questions"] if item["answerable"] and not item["multi_source"]
    )
    question["multi_source"] = True
    with pytest.raises(EvaluationError):
        load_dataset(_write_dataset(tmp_path, payload))

    payload = _raw_dataset()
    question = _unanswerable(payload)
    question["reference_spans"] = copy.deepcopy(_answerable(payload)["reference_spans"])
    with pytest.raises(EvaluationError):
        load_dataset(_write_dataset(tmp_path, payload))

    payload = _raw_dataset()
    question = _answerable(payload)
    question["expected_outcome"] = "insufficient_evidence"
    with pytest.raises(EvaluationError):
        load_dataset(_write_dataset(tmp_path, payload))


def test_dataset_rejects_truncated_unanswerable_query_terms(tmp_path: Path) -> None:
    vocabulary: set[str] = set()
    for doc in load_corpus():
        spans, _ = analyze_text(doc.content)
        for span in spans:
            vocabulary.update(span.expanded)
    fillers: list[str] = []
    counter = 0
    while len(fillers) < 32:
        candidate = f"zzq{counter}"
        counter += 1
        if candidate not in vocabulary:
            fillers.append(candidate)
    payload = _raw_dataset()
    question = _unanswerable(payload)
    question["question"] = " ".join([*fillers, "Python"])
    details, truncated, _ = query_term_details(question["question"])
    assert truncated is True
    assert all(token not in vocabulary for token, _ in details)
    with pytest.raises(EvaluationError) as error:
        load_dataset(_write_dataset(tmp_path, payload))
    assert error.value.code == "evaluation_dataset_invalid"


def test_dataset_rejects_oversized_file(tmp_path: Path) -> None:
    raw = json.dumps(_raw_dataset(), ensure_ascii=False)
    padded = tmp_path / "huge.json"
    padded.write_text(raw + " " * 600_000, encoding="utf-8")
    with pytest.raises(EvaluationError) as error:
        load_dataset(padded)
    assert error.value.code == "evaluation_dataset_invalid"


def test_dataset_sha256_matches_file_bytes() -> None:
    raw = (Path("src/scout/evaluation/data") / DATASET_FILE).read_bytes()
    assert hashlib.sha256(raw).hexdigest() == DATASET_SHA256
