from dataclasses import replace
from importlib import resources
from uuid import uuid4

import pytest
from pydantic import ValidationError

from scout.config import Settings
from scout.corpus.fixtures import (
    FixtureBundle,
    find_fixture,
    load_fixture_bundle,
    normalize_question,
    parse_fixture_bundle,
    validate_fixture,
)
from scout.corpus.generator import (
    KINDS,
    audit_corpus,
    canonical_json,
    compute_counts,
    corpus_digest,
    load_corpus,
)
from scout.corpus.ids import source_id_for, version_id_for
from scout.corpus.text import content_hash, normalize_text

GOLDEN_DIGEST = "sha256:26c8a37cc0ffb8d0e838cfeb4ad0833559121d0f4308a2556825ca68251433a8"


def _by_slug(docs: list) -> dict[str, list]:
    result: dict[str, list] = {}
    for doc in docs:
        result.setdefault(doc.slug, []).append(doc)
    return result


def test_corpus_structure_and_counts() -> None:
    docs = load_corpus()
    counts = compute_counts(docs)
    assert len(docs) == 45
    assert counts.total == 45
    assert counts.sources == 40
    assert counts.content_hashes == 44
    assert counts.by_kind == {
        "vacancy": 30,
        "resume": 1,
        "project": 3,
        "course": 1,
        "note": 10,
    }
    assert sum(counts.by_kind.values()) == counts.total
    for doc in docs:
        assert doc.kind in KINDS
        assert doc.synthetic is True
        assert doc.origin == "synthetic"
        assert doc.corpus_revision == "s01-v1"
        assert doc.content == normalize_text(doc.content)
        assert doc.content_hash == content_hash(doc.content)
        assert len(doc.content_hash) == 64


def test_golden_digest_deterministic() -> None:
    first = load_corpus()
    second = load_corpus()
    assert corpus_digest(first) == GOLDEN_DIGEST
    assert corpus_digest(second) == GOLDEN_DIGEST
    assert [str(doc.id) for doc in first] == [str(doc.id) for doc in second]
    assert [doc.content_hash for doc in first] == [doc.content_hash for doc in second]


def test_ids_are_stable_uuid5() -> None:
    docs = load_corpus()
    for doc in docs:
        assert doc.id == version_id_for(doc.slug, doc.revision)
        assert doc.source_id == source_id_for(doc.slug)
        assert doc.id.version == 5
        assert doc.source_id.version == 5
    ids = [str(doc.id) for doc in docs]
    assert len(set(ids)) == 45
    assert source_id_for("vacancy-control-a") == source_id_for("vacancy-control-a")
    assert version_id_for("note-target-role", 1) != version_id_for("note-target-role", 2)


def test_control_story_documents() -> None:
    docs = load_corpus()
    by_slug = _by_slug(docs)
    control = [doc for doc in docs if doc.metadata.get("scenario") == "control_story"]
    assert len(control) == 4
    roles = {doc.metadata["role_in_scenario"]: doc for doc in control}
    assert set(roles) == {"A", "A_copy", "B", "C"}

    doc_a = roles["A"]
    doc_a_copy = roles["A_copy"]
    doc_b = roles["B"]
    doc_c = roles["C"]

    assert doc_a.source_id != doc_a_copy.source_id
    assert doc_a.id != doc_a_copy.id
    assert doc_a.content == doc_a_copy.content
    assert doc_a.content_hash == doc_a_copy.content_hash
    assert doc_a.title == doc_a_copy.title
    assert doc_a_copy.metadata["copy_of_slug"] == "vacancy-control-a"

    required_a = doc_a.content.split("Nice to have (preferred):")[0].casefold()
    preferred_a = (
        doc_a.content.split("Nice to have (preferred):")[1].split("Responsibilities:")[0].casefold()
    )
    assert "python" in required_a
    assert "rag" in preferred_a
    assert "rag" not in required_a

    required_b = doc_b.content.split("Preferred:")[0].casefold()
    assert "python" in required_b
    assert "rag" in required_b

    required_c = doc_c.content.split("Preferred:")[0].casefold()
    assert "typescript" in required_c
    assert "python" not in required_c
    assert "rag" not in required_c

    general = [
        doc for doc in docs if doc.kind == "vacancy" and doc.metadata.get("scenario") == "general"
    ]
    assert len(general) == 26
    assert len(by_slug["vacancy-control-a"]) == 1


def test_profile_evidence_boundaries() -> None:
    docs = load_corpus()
    profile = [doc for doc in docs if doc.kind in {"resume", "project", "course"}]
    assert len(profile) == 5
    resumes = [doc for doc in profile if doc.kind == "resume"]
    projects = [doc for doc in profile if doc.kind == "project"]
    courses = [doc for doc in profile if doc.kind == "course"]
    assert len(resumes) == 1
    assert len(projects) == 3
    assert len(courses) == 1

    resume = resumes[0]
    course = courses[0]
    assert resume.metadata["evidence_type"] == "resume"
    assert resume.metadata["commercial_rag"] is False
    assert "no commercial experience claimed" in resume.content.casefold()

    assert course.metadata["evidence_type"] == "coursework"
    assert course.metadata["commercial"] is False
    assert "учебное знакомство с rag" in course.content.casefold()
    assert "коммерческого опыта оценки rag нет" in course.content.casefold()

    for project in projects:
        assert project.metadata["evidence_type"] == "personal_project"
        assert project.metadata["commercial"] is False
        assert (
            "no rag" in project.content.casefold() or "no rag or llm" in project.content.casefold()
        )
    ts_projects = [doc for doc in projects if "TypeScript" in doc.metadata.get("skills", [])]
    assert len(ts_projects) >= 1

    for doc in profile:
        if doc.kind == "course":
            assert doc.metadata["commercial"] is False
        else:
            assert doc.metadata.get("commercial", False) is False
            assert "commercial rag" not in doc.content.casefold()


def test_notes_have_conflicting_revisions() -> None:
    docs = load_corpus()
    notes = [doc for doc in docs if doc.kind == "note"]
    assert len(notes) == 10
    grouped: dict[str, list] = {}
    for note in notes:
        grouped.setdefault(note.slug, []).append(note)
    assert len(grouped) == 5
    for slug, revisions in grouped.items():
        assert len(revisions) == 2, slug
        assert sorted(doc.revision for doc in revisions) == [1, 2]
        assert len({doc.source_id for doc in revisions}) == 1
        assert len({doc.id for doc in revisions}) == 2
        assert revisions[0].content != revisions[1].content
        assert all(doc.metadata["conflict"] is True for doc in revisions)
        assert all(doc.metadata["preference_only"] is True for doc in revisions)


def test_fixture_bundle_and_question_matching() -> None:
    bundle = load_fixture_bundle()
    assert bundle.fixture_revision == "s01-fixtures-v1"
    assert bundle.corpus_revision == "s01-v1"
    assert len(bundle.entries) == 1
    entry = bundle.entries[0]
    assert entry.outcome == "insufficient_evidence"
    assert entry.claims[0].status == "not_confirmed"
    assert entry.missing_evidence
    ru = "Где от меня требуют опыт оценки RAG и что из моих работ это подтверждает?"
    en = "Where do they require experience evaluating RAG and what in my work confirms it?"
    assert find_fixture(bundle, ru) is entry
    assert find_fixture(bundle, f"  {ru.upper()}  ") is entry
    assert find_fixture(bundle, f"{en}   extra") is None
    assert find_fixture(bundle, en) is entry
    assert find_fixture(bundle, "unknown question") is None
    assert normalize_question("  A\tB\nC  ") == "a b c"


def test_fixture_citations_match_corpus() -> None:
    bundle = load_fixture_bundle()
    entry = bundle.entries[0]
    docs = {doc.id: doc for doc in load_corpus()}
    assert len(entry.citations) == 2
    cited_kinds = set()
    for citation in entry.citations:
        doc = docs[citation.version_id]
        cited_kinds.add(doc.kind)
        assert citation.source_id == doc.source_id
        assert citation.revision == doc.revision
        assert citation.content_hash == doc.content_hash
        assert citation.quote.strip()
        assert 0 <= citation.char_start < citation.char_end <= len(doc.content)
        assert doc.content[citation.char_start : citation.char_end] == citation.quote
    assert "course" in cited_kinds
    assert "resume" in cited_kinds


def test_validate_fixture_accepts_expected_corpus() -> None:
    bundle = load_fixture_bundle()
    entry = bundle.entries[0]
    docs = load_corpus()
    assert validate_fixture(bundle, entry, docs, docs) == []


def test_validate_fixture_rejects_corrupted_corpus() -> None:
    bundle = load_fixture_bundle()
    entry = bundle.entries[0]
    docs = load_corpus()

    assert "corpus_audit_failed" in validate_fixture(bundle, entry, [], docs)

    tampered = list(docs)
    target_index = next(i for i, doc in enumerate(docs) if doc.kind == "course")
    tampered[target_index] = replace(
        docs[target_index], content=docs[target_index].content + " extra"
    )
    assert validate_fixture(bundle, entry, tampered, docs)

    missing = [doc for i, doc in enumerate(docs) if i != target_index]
    assert "corpus_audit_failed" in validate_fixture(bundle, entry, missing, docs)

    metadata_changed = list(docs)
    changed_metadata = dict(docs[target_index].metadata)
    changed_metadata["commercial"] = True
    metadata_changed[target_index] = replace(docs[target_index], metadata=changed_metadata)
    assert validate_fixture(bundle, entry, metadata_changed, docs)


@pytest.mark.parametrize(
    "update",
    [
        {"source_id": uuid4()},
        {"revision": 2},
        {"content_hash": "0" * 64},
        {"version_id": uuid4()},
    ],
)
def test_validate_fixture_rejects_wrong_citation_identity(update: dict) -> None:
    bundle = load_fixture_bundle()
    entry = bundle.entries[0]
    docs = load_corpus()
    first = entry.citations[0].model_copy(update=update)
    modified_entry = entry.model_copy(update={"citations": [first, *entry.citations[1:]]})
    modified_bundle = FixtureBundle(
        fixture_revision=bundle.fixture_revision,
        corpus_revision=bundle.corpus_revision,
        entries=[modified_entry],
    )
    problems = validate_fixture(modified_bundle, modified_entry, docs, docs)
    assert problems


@pytest.mark.parametrize(
    "update",
    [
        {"char_start": -1},
        {"char_end": 100000},
        {"char_start": 292, "char_end": 292},
        {"char_start": 440, "char_end": 292},
        {"quote": ""},
        {"quote": "   "},
        {"quote": "wrong slice"},
    ],
)
def test_validate_fixture_rejects_wrong_citation_bounds_and_quote(update: dict) -> None:
    bundle = load_fixture_bundle()
    entry = bundle.entries[0]
    docs = load_corpus()
    first = entry.citations[0].model_copy(update=update)
    modified_entry = entry.model_copy(update={"citations": [first, *entry.citations[1:]]})
    modified_bundle = FixtureBundle(
        fixture_revision=bundle.fixture_revision,
        corpus_revision=bundle.corpus_revision,
        entries=[modified_entry],
    )
    assert validate_fixture(modified_bundle, modified_entry, docs, docs)


def test_validate_fixture_rejects_wrong_bundle_revision() -> None:
    bundle = load_fixture_bundle()
    entry = bundle.entries[0]
    docs = load_corpus()
    modified_bundle = FixtureBundle(
        fixture_revision=bundle.fixture_revision,
        corpus_revision="s01-v999",
        entries=[entry],
    )
    assert validate_fixture(modified_bundle, entry, docs, docs)


def test_validate_fixture_rejects_wrong_fixture_revision() -> None:
    bundle = load_fixture_bundle()
    entry = bundle.entries[0]
    docs = load_corpus()
    modified_bundle = FixtureBundle(
        fixture_revision="s01-fixtures-v999",
        corpus_revision=bundle.corpus_revision,
        entries=[entry],
    )
    assert "fixture_revision_mismatch" in validate_fixture(modified_bundle, entry, docs, docs)


def _fixture_text_with_revision(revision: str) -> str:
    raw = (
        resources.files("scout.corpus")
        .joinpath("data")
        .joinpath("prerecorded_answers.v1.json")
        .read_text(encoding="utf-8")
    )
    return raw.replace('"fixture_revision": "s01-fixtures-v1"', f'"fixture_revision": "{revision}"')


def test_fixture_loader_defers_revision_check_to_replay() -> None:
    bundle = parse_fixture_bundle(_fixture_text_with_revision("s01-fixtures-v999"))
    assert bundle.fixture_revision == "s01-fixtures-v999"
    docs = load_corpus()
    problems = validate_fixture(bundle, bundle.entries[0], docs, docs)
    assert "fixture_revision_mismatch" in problems


def test_audit_rejects_non_object_and_float_metadata() -> None:
    docs = load_corpus()
    target = next(doc for doc in docs if doc.slug == "vacancy-control-a-copy")
    pairs_version = list(docs)
    pairs_index = docs.index(target)
    pairs_version[pairs_index] = replace(
        target, metadata=[[k, v] for k, v in target.metadata.items()]
    )
    audit_pairs = audit_corpus(pairs_version, docs)
    assert audit_pairs.ok is False
    assert audit_pairs.integrity == "mismatch"
    assert "metadata_type_invalid:vacancy-control-a-copy" in audit_pairs.problems
    assert "metadata_mismatch:vacancy-control-a-copy" in audit_pairs.problems

    float_version = list(docs)
    float_version[0] = replace(docs[0], metadata={**docs[0].metadata, "score": 1.5})
    audit_float = audit_corpus(float_version, docs)
    assert audit_float.ok is False
    assert audit_float.integrity == "mismatch"
    assert audit_float.actual_digest is None
    assert "actual_digest_uncomputable" in audit_float.problems
    assert f"metadata_mismatch:{docs[0].slug}" in audit_float.problems


def test_audit_corpus_detects_corruption() -> None:
    docs = load_corpus()
    assert audit_corpus(docs, docs).ok is True
    assert audit_corpus(docs, docs).integrity == "ok"

    empty = audit_corpus([], docs)
    assert empty.ok is False
    assert empty.integrity == "empty"
    assert empty.actual_digest is None
    assert len(empty.missing) == 45

    changed = list(docs)
    changed[0] = replace(docs[0], content=docs[0].content + " tampered")
    problems = audit_corpus(changed, docs).problems
    assert f"content_hash_mismatch:{docs[0].slug}" in problems
    assert f"content_mismatch:{docs[0].slug}" in problems

    not_normalized = list(docs)
    not_normalized[0] = replace(docs[0], content=docs[0].content + "\r\n")
    problems = audit_corpus(not_normalized, docs).problems
    assert f"not_normalized:{docs[0].slug}" in problems

    metadata_changed = list(docs)
    meta = dict(docs[0].metadata)
    meta["language"] = "xx"
    metadata_changed[0] = replace(docs[0], metadata=meta)
    assert f"metadata_mismatch:{docs[0].slug}" in audit_corpus(metadata_changed, docs).problems

    title_changed = list(docs)
    title_changed[0] = replace(docs[0], title="Different title")
    audit = audit_corpus(title_changed, docs)
    assert audit.ok is False
    assert audit.expected_digest != audit.actual_digest
    assert f"title_mismatch:{docs[0].slug}" in audit.problems

    extra = [*docs, replace(docs[0], id=uuid4(), slug="extra-slug", source_id=uuid4())]
    audit_extra = audit_corpus(extra, docs)
    assert audit_extra.ok is False
    assert len(audit_extra.unexpected) == 1


def test_canonical_json_rejects_floats() -> None:
    with pytest.raises(ValueError):
        canonical_json({"value": 1.5})
    canonical_json({"b": [1, True, "x"], "a": {"z": 2}})


def test_settings_validation() -> None:
    defaults = Settings(_env_file=None)
    assert defaults.mode == "demo"
    assert defaults.demo_source_delay_ms == 0
    valid = Settings(_env_file=None, mode="live", demo_source_delay_ms=2000)
    assert valid.mode == "live"
    assert valid.demo_source_delay_ms == 2000

    with pytest.raises(ValidationError):
        Settings(_env_file=None, mode="staging")
    for invalid_delay in (-1, 10001, "fast"):
        with pytest.raises(ValidationError):
            Settings(_env_file=None, demo_source_delay_ms=invalid_delay)
