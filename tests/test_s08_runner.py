import json
from dataclasses import replace
from uuid import UUID

import pytest

from scout.evaluation.dataset import load_dataset
from scout.evaluation.errors import EvaluationError
from scout.evaluation.ids import EVALUATION_WORKSPACE_ID
from scout.evaluation.langfuse import build_otlp_payload
from scout.evaluation.runner import (
    _answer_split_payloads,
    _retrieval_row,
    _stable_retrieval_config,
    _validate_candidates,
    _validate_coverage,
    _validate_run_arguments,
    run_evaluation,
)
from scout.evaluation.traces import TraceEvent
from scout.evaluation.workspace import EvaluationSnapshot, SnapshotVersion
from scout.limits import MAX_EVALUATION_TRACE_EXPORT_BYTES
from scout.search import SearchResult
from tests.s08_support import (
    make_eval_settings,
    make_passage,
    make_question,
    prepare_eval_workspace,
)

RUN_ID = UUID("aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee")


def test_refusal_target_scales_with_custom_dataset() -> None:
    rows = [
        {
            "answerable": False,
            "correct_refusal": i < 8,
            "outcome_matches_expected": True,
            "split": "dev",
            "status": "ok",
        }
        for i in range(20)
    ]
    target = _answer_split_payloads(rows)["full"]["summary"]["refusal_target"]
    assert target == {"minimum_correct_refusals": 16, "target_status": "not_met"}
    assert (
        _answer_split_payloads([])["full"]["summary"]["refusal_target"]["target_status"]
        == "not_applicable"
    )


TOP_LEVEL_KEYS = {
    "schema_revision",
    "run_id",
    "created_at",
    "run_status",
    "errors",
    "dataset",
    "corpus",
    "config",
    "retrieval",
    "answers",
    "model_evaluation",
    "manual_claim_support",
    "trace_export",
}


def _all_keys(value):
    keys = set()
    if isinstance(value, dict):
        for key, item in value.items():
            keys.add(key)
            keys.update(_all_keys(item))
    elif isinstance(value, list):
        for item in value:
            keys.update(_all_keys(item))
    return keys


def _snapshot() -> tuple[EvaluationSnapshot, SnapshotVersion]:
    source_id = UUID("11111111-1111-4111-8111-111111111111")
    version_id = UUID("22222222-2222-4222-8222-222222222222")
    generation_id = UUID("33333333-3333-4333-8333-333333333333")
    version = SnapshotVersion(
        source_id=source_id,
        version_id=version_id,
        content_hash="a" * 64,
        generation_id=generation_id,
        index_config_id="cfg-1",
        kind="vacancy",
    )
    snapshot = EvaluationSnapshot(
        snapshot_digest="sha256:" + "b" * 64,
        corpus_revision="s01-v1",
        versions={version_id: version},
        index_config_id="cfg-1",
        index_profile={
            "index_config_id": "cfg-1",
            "embedding_model": "local-hash-v1",
            "dimension": 384,
            "metric": "cosine",
            "tokenizer_id": "tok",
            "chunker_revision": "chunk",
            "max_tokens": 450,
            "overlap_tokens": 60,
            "chunk_normalization": "chunk-v1",
            "model_normalization": "model-v1",
        },
    )
    return snapshot, version


def test_runner_config_helpers_and_validation() -> None:
    snapshot, version = _snapshot()
    result = SearchResult(
        candidates=[],
        vector_space=None,
        coverage={
            "matched_sources": 40,
            "allowed_sources": 40,
            "searchable_sources": 40,
            "candidate_count": 0,
            "skipped": {
                "deleted": 0,
                "archived": 0,
                "excluded": 0,
                "no_current_version": 0,
                "unindexed": 0,
                "unsupported_model": 0,
                "incompatible_generation": 0,
                "oversized_passage": 0,
                "authorization_dropped": 0,
            },
        },
        retrieval_config={},
        corpus_revision=snapshot.snapshot_digest,
    )
    assert _validate_coverage(result, 40)["deleted"] == 0
    bad_skip = dict(result.coverage)
    bad_skip["skipped"] = {**result.coverage["skipped"], "unsupported_model": 1}
    with pytest.raises(EvaluationError) as error:
        _validate_coverage(replace(result, coverage=bad_skip), 40)
    assert error.value.code == "evaluation_coverage_incomplete"
    unknown_skip = dict(result.coverage)
    unknown_skip["skipped"] = {**result.coverage["skipped"], "mystery": 0}
    with pytest.raises(EvaluationError):
        _validate_coverage(replace(result, coverage=unknown_skip), 40)
    missing_skip = dict(result.coverage)
    missing_skip["skipped"] = {"deleted": 0}
    with pytest.raises(EvaluationError):
        _validate_coverage(replace(result, coverage=missing_skip), 40)
    wrong_sources = dict(result.coverage)
    wrong_sources["matched_sources"] = 39
    with pytest.raises(EvaluationError):
        _validate_coverage(replace(result, coverage=wrong_sources), 40)
    foreign = make_passage(
        source_id=UUID("44444444-4444-4444-8444-444444444444"),
        version_id=UUID("55555555-5555-4555-8555-555555555555"),
    )
    assert _validate_candidates([foreign], snapshot) == 1
    wrong_generation = make_passage(
        source_id=version.source_id,
        version_id=version.version_id,
        generation_id=UUID("66666666-6666-4666-8666-666666666666"),
        index_config_id="cfg-1",
        content_hash=version.content_hash,
    )
    with pytest.raises(EvaluationError) as error:
        _validate_candidates([wrong_generation], snapshot)
    assert error.value.code == "evaluation_snapshot_mismatch"
    stable = _stable_retrieval_config(
        {
            "mode": "hybrid-rrf-v1",
            "strategy": "hybrid",
            "reranker": "none",
            "embedding_model": "local-hash-v1",
            "dimension": 384,
            "metric": "cosine",
            "normalization": "model-v1",
            "limit": 10,
            "candidate_limit": 20,
            "base_pool_limit": 20,
            "fused_candidate_limit": 10,
            "lexical_config": {
                "dictionary": "simple",
                "normalization": "scout-lexical-v1",
                "ranking": "ts_rank_cd_norm32",
                "query_term_limit": 32,
                "query_term_count": 99,
                "query_terms_truncated": True,
                "oversized_query_terms": 4,
            },
            "fusion": {"method": "rrf"},
            "reranker_config": {"name": "none"},
            "counts": {"vector": 1},
        }
    )
    assert "counts" not in stable
    assert "query_term_count" not in stable["lexical_config"]
    assert "query_terms_truncated" not in stable["lexical_config"]
    assert "oversized_query_terms" not in stable["lexical_config"]
    assert stable["lexical_config"]["query_term_limit"] == 32

    question = make_question(
        question_id="q-test",
        references=(),
        answerable=False,
        expected_outcome="insufficient_evidence",
        refusal_reason="not_in_corpus",
    )
    row_coverage = dict(result.coverage)
    row_coverage["matched_sources"] = 1
    row_coverage["allowed_sources"] = 1
    row_coverage["searchable_sources"] = 1
    row = _retrieval_row(
        question,
        SearchResult(
            candidates=[foreign],
            vector_space={
                "embedding_model": "local-hash-v1",
                "dimension": 384,
                "metric": "cosine",
                "normalization": "model-v1",
            },
            coverage=row_coverage,
            retrieval_config={
                "mode": "hybrid-rrf-v1",
                "strategy": "hybrid",
                "reranker": "none",
                "embedding_model": "local-hash-v1",
                "dimension": 384,
                "metric": "cosine",
                "normalization": "model-v1",
                "limit": 10,
                "candidate_limit": 20,
                "base_pool_limit": 20,
                "fused_candidate_limit": 10,
                "lexical_config": {
                    "dictionary": "simple",
                    "normalization": "scout-lexical-v1",
                    "ranking": "ts_rank_cd_norm32",
                    "query_term_limit": 32,
                    "query_term_count": 1,
                    "query_terms_truncated": False,
                    "oversized_query_terms": 0,
                },
                "fusion": {
                    "method": "rrf",
                    "k": 60,
                    "weights": {"vector": 1.0, "lexical": 1.0},
                },
                "reranker_config": {"name": "none"},
            },
            corpus_revision=snapshot.snapshot_digest,
            strategy="hybrid",
            reranker="none",
        ),
        snapshot,
        "hybrid",
        10,
        1.2,
    )
    assert row["question_id"] == "q-test"
    assert row["observed_corpus_revision"] == snapshot.snapshot_digest
    assert row["observed_config"]["strategy"] == "hybrid"
    assert row["latency_ms"] == 1.2
    assert row["recall_at_5"] is None
    assert row["workspace_mix_violations"] == 1
    assert row["candidates"][0]["source_id"] == str(foreign.source_id)

    base_args = {
        "limit": 10,
        "context_top_k": 5,
        "answer_model": "demo",
        "answer_strategy": "hybrid",
        "reranker": "none",
    }
    _validate_run_arguments(**base_args)
    _validate_run_arguments(**{**base_args, "limit": 5})
    _validate_run_arguments(**{**base_args, "context_top_k": 1})
    for bad in (
        {"limit": 4},
        {"limit": 11},
        {"context_top_k": 0},
        {"context_top_k": 6},
        {"answer_model": "bogus"},
        {"answer_strategy": "bogus"},
        {"reranker": "bogus"},
    ):
        with pytest.raises(EvaluationError) as error:
            _validate_run_arguments(**{**base_args, **bad})
        assert error.value.code == "validation_error"

    full_result = SearchResult(
        candidates=[],
        vector_space={
            "embedding_model": "local-hash-v1",
            "dimension": 384,
            "metric": "cosine",
            "normalization": "model-v1",
        },
        coverage=row_coverage,
        retrieval_config={
            "mode": "hybrid-rrf-v1",
            "strategy": "hybrid",
            "reranker": "none",
            "embedding_model": "local-hash-v1",
            "dimension": 384,
            "metric": "cosine",
            "normalization": "model-v1",
            "limit": 10,
            "candidate_limit": 20,
            "base_pool_limit": 20,
            "fused_candidate_limit": 10,
            "lexical_config": {
                "dictionary": "simple",
                "normalization": "scout-lexical-v1",
                "ranking": "ts_rank_cd_norm32",
                "query_term_limit": 32,
                "query_term_count": 1,
                "query_terms_truncated": False,
                "oversized_query_terms": 0,
            },
            "fusion": {
                "method": "rrf",
                "k": 60,
                "weights": {"vector": 1.0, "lexical": 1.0},
            },
            "reranker_config": {"name": "none"},
        },
        corpus_revision=snapshot.snapshot_digest,
        strategy="hybrid",
        reranker="none",
    )
    with pytest.raises(EvaluationError) as error:
        _retrieval_row(
            question, full_result, snapshot, "hybrid", 10, 1.0, reranker="local-coverage-v1"
        )
    assert error.value.code == "evaluation_snapshot_mismatch"
    with pytest.raises(EvaluationError) as error:
        _retrieval_row(
            question,
            replace(full_result, corpus_revision="sha256:" + "c" * 64),
            snapshot,
            "hybrid",
            10,
            1.0,
        )
    assert error.value.code == "evaluation_snapshot_mismatch"
    with pytest.raises(EvaluationError) as error:
        _retrieval_row(
            question,
            replace(
                full_result,
                vector_space={
                    "embedding_model": "local-hash-v1",
                    "dimension": 128,
                    "metric": "cosine",
                    "normalization": "model-v1",
                },
            ),
            snapshot,
            "hybrid",
            10,
            1.0,
        )
    assert error.value.code == "evaluation_snapshot_mismatch"
    with pytest.raises(EvaluationError) as error:
        _retrieval_row(
            question,
            replace(
                full_result,
                retrieval_config={
                    **full_result.retrieval_config,
                    "reranker": "local-coverage-v1",
                },
            ),
            snapshot,
            "hybrid",
            10,
            1.0,
        )
    assert error.value.code == "evaluation_snapshot_mismatch"


async def test_run_validation_bounds_fail_before_artifact(test_url: str, tmp_path) -> None:
    settings = make_eval_settings(test_url, tmp_path)
    output = tmp_path / "invalid"
    for kwargs in (
        {"limit": 4},
        {"limit": 11},
        {"context_top_k": 0},
        {"context_top_k": 6},
        {"answer_model": "bogus"},
        {"answer_strategy": "bogus"},
        {"reranker": "bogus"},
    ):
        with pytest.raises(EvaluationError) as error:
            await run_evaluation(settings, output_dir=output, run_id=RUN_ID, **kwargs)
        assert error.value.code == "validation_error"
        assert not output.exists()


async def test_live_requested_blocked_demo_mode_writes_artifact(test_url: str, tmp_path) -> None:
    settings = make_eval_settings(test_url, tmp_path)
    await prepare_eval_workspace(settings)
    output = tmp_path / "live-blocked"
    result = await run_evaluation(
        settings,
        output_dir=output,
        run_id=RUN_ID,
        answer_model="live",
        answer_strategy="hybrid",
        reranker="none",
        limit=10,
        context_top_k=5,
    )
    assert result["exit_code"] == 2
    assert result["run_status"] == "incomplete"
    assert result["error_code"] == "demo_mode"
    artifact = result["artifact"]
    assert artifact["run_status"] == "incomplete"
    assert artifact["errors"] == ["demo_mode"]
    assert artifact["answers"] == {}
    assert artifact["retrieval"]["vector"]["full"]["summary"]["questions_total"] == 40
    live = artifact["model_evaluation"]["live_model"]
    assert live["requested"] is True
    assert live["configured"] is False
    assert live["status"] == "not_run"
    assert live["reason"] == "demo_mode"
    assert live["calls_made"] == 0
    assert "passed" not in _all_keys(artifact)
    events = [
        json.loads(line)
        for line in (output / "traces.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert events[-1]["event"] == "run_failed"
    assert events[-1]["error_code"] == "demo_mode"
    assert events[-1]["status"] == "incomplete"


async def test_full_demo_evaluation_artifacts_and_metrics(test_url: str, tmp_path) -> None:
    settings = make_eval_settings(test_url, tmp_path)
    await prepare_eval_workspace(settings)
    output = tmp_path / "evidence"
    result = await run_evaluation(
        settings,
        output_dir=output,
        run_id=RUN_ID,
        answer_model="demo",
        answer_strategy="hybrid",
        reranker="none",
        limit=10,
        context_top_k=5,
    )
    assert result["exit_code"] == 0
    assert result["run_status"] == "completed"
    assert result["run_id"] == str(RUN_ID)
    artifact = json.loads((output / "evaluation-run.json").read_text(encoding="utf-8"))
    assert set(artifact) == TOP_LEVEL_KEYS
    assert "passed" not in _all_keys(artifact)
    assert artifact["schema_revision"] == "s08-evaluation-v1"
    assert artifact["run_status"] == "completed"
    assert artifact["errors"] == []
    assert artifact["dataset"]["basename"] == "eval_dataset.v1.json"
    assert str(tmp_path) not in json.dumps(artifact)
    assert artifact["dataset"]["sha256"] == (
        "a80fb8aec73e4c75f478304e784460cf00bb0cfe2c48f8135e0b878fa662ddf8"
    )
    assert artifact["dataset"]["counts"]["questions_total"] == 40
    assert artifact["corpus"]["evaluation_workspace_id"] == str(EVALUATION_WORKSPACE_ID)
    assert artifact["corpus"]["versions_count"] == 40
    assert artifact["corpus"]["snapshot_digest"].startswith("sha256:")
    snapshot_digest = artifact["corpus"]["snapshot_digest"]
    assert set(artifact["retrieval"]) == {"vector", "lexical", "hybrid"}
    for strategy in ("vector", "lexical", "hybrid"):
        assert set(artifact["retrieval"][strategy]) == {"full", "dev", "held_out"}
        full = artifact["retrieval"][strategy]["full"]
        assert full["summary"]["questions_total"] == 40
        assert full["summary"]["answerable_questions"] == 30
        assert full["summary"]["unanswerable_questions"] == 10
        assert full["summary"]["errors"] == 0
        assert full["summary"]["workspace_mix_violations"] == 0
        assert full["summary"]["space_mix_violations"] == 0
        assert full["summary"]["incompatible_skipped_total"] == 0
        assert full["summary"]["cost_estimate_total"] == 0.0
        assert isinstance(full["summary"]["recall_at_5"], float)
        assert isinstance(full["summary"]["mrr"], float)
        assert isinstance(full["summary"]["p50_ms"], float)
        assert isinstance(full["summary"]["p95_ms"], float)
        assert len(full["questions"]) == 40
        assert artifact["retrieval"][strategy]["dev"]["summary"]["questions_total"] == 25
        assert artifact["retrieval"][strategy]["held_out"]["summary"]["questions_total"] == 15
        for row in full["questions"]:
            assert row["observed_corpus_revision"] == snapshot_digest
            assert (
                row["observed_index_config_id"]
                == artifact["corpus"]["index_profile"]["index_config_id"]
            )
            assert row["observed_vector_space"]["embedding_model"] == "local-hash-v1"
            assert row["observed_config"]["strategy"] == strategy
            assert "query_term_count" not in row["observed_config"]["lexical_config"]
            assert row["coverage"]["skipped"]["deleted"] == 0
            assert len(row["candidates"]) <= 10
            for candidate in row["candidates"]:
                assert set(candidate) == {
                    "chunk_id",
                    "source_id",
                    "version_id",
                    "generation_id",
                    "index_config_id",
                    "rank",
                    "score",
                    "char_start",
                    "char_end",
                }
    assert set(artifact["answers"]) == {"demo_reference"}
    demo_answer = artifact["answers"]["demo_reference"]
    full_answer = demo_answer["full"]
    summary = full_answer["summary"]
    assert summary["questions_total"] == 40
    assert summary["failed_questions"] == 0
    assert summary["correct_refusals"] >= 8
    assert summary["refusal_target"]["minimum_correct_refusals"] == 8
    assert summary["refusal_target"]["target_status"] == "met"
    assert summary["fabricated_citations_final"] == 0
    assert summary["citation_validity_rate"] == 1.0
    assert summary["outcome_matches_expected"] == 40
    assert summary["cost_estimate_total"] == 0.0
    assert demo_answer["dev"]["summary"]["refusal_target"] is None
    assert demo_answer["held_out"]["summary"]["refusal_target"] is None
    assert len(full_answer["questions"]) == 40
    for row in full_answer["questions"]:
        assert "claim_text" not in row
        assert "quote" not in row
        assert isinstance(row["claims_count"], int)
        assert row["fabricated_citations_final"] == 0
        assert isinstance(row["latency_ms"], float)
    assert artifact["model_evaluation"]["demo_reference"]["status"] == "completed"
    assert artifact["model_evaluation"]["demo_reference"]["simulated"] is True
    assert artifact["model_evaluation"]["live_model"]["status"] == "not_run"
    assert artifact["model_evaluation"]["live_model"]["reason"] == "live_model_not_requested"
    assert artifact["model_evaluation"]["live_model"]["calls_made"] == 0
    assert artifact["manual_claim_support"]["status"] == "not_reviewed"
    assert artifact["manual_claim_support"]["reviewed_claims"] == 0
    assert artifact["manual_claim_support"]["total_claims"] == summary["claims_count"]
    assert artifact["trace_export"]["enabled"] is False
    assert artifact["trace_export"]["status"] == "disabled"
    assert artifact["trace_export"]["reason"] == "langfuse_disabled"

    report = (output / "evaluation-report.md").read_text(encoding="utf-8")
    assert "Scope: deterministic synthetic" in report
    assert "eval_dataset.v1.json" in report
    assert "Full refusal target" in report
    assert "passed" not in report.lower()
    trace_lines = (output / "traces.jsonl").read_text(encoding="utf-8").splitlines()
    events = [json.loads(line) for line in trace_lines]
    assert events[0]["event"] == "run_started"
    assert events[-1]["event"] == "run_completed"
    event_names = [item["event"] for item in events]
    assert event_names.count("retrieval_completed") == 120
    assert event_names.count("answer_completed") == 40
    assert len(events) == 162
    dataset = load_dataset()
    event_objects = [
        TraceEvent(
            sequence=event["sequence"],
            event=event["event"],
            span_id=event["span_id"],
            parent_span_id=event["parent_span_id"],
            ts=event["ts"],
            start_ns=0,
            end_ns=1,
            duration_ms=event["duration_ms"],
            question_id=event["question_id"],
            stage=event["stage"],
            strategy=event["strategy"],
            reranker=event["reranker"],
            split=event["split"],
            status=event["status"],
            error_code=event["error_code"],
            counts=event["counts"],
            ids=event["ids"],
            outcome=event["outcome"],
            validation_error_codes=event["validation_error_codes"],
        )
        for event in events
    ]
    otlp_payload = json.dumps(
        build_otlp_payload(RUN_ID, event_objects),
        ensure_ascii=False,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    assert len(otlp_payload) <= MAX_EVALUATION_TRACE_EXPORT_BYTES
    allowed_trace_keys = {
        "schema_revision",
        "run_id",
        "trace_id",
        "sequence",
        "span_id",
        "parent_span_id",
        "event",
        "ts",
        "duration_ms",
        "question_id",
        "stage",
        "strategy",
        "reranker",
        "split",
        "status",
        "error_code",
        "counts",
        "ids",
        "outcome",
        "validation_error_codes",
    }
    assert all(set(event) == allowed_trace_keys for event in events)
    assert all(event["question_id"] is None or "." not in event["question_id"] for event in events)
    sentinels = [item.question for item in dataset.questions]
    sentinels += [
        "Python engineering experience is required.",
        "Commercial experience evaluating RAG pipelines is required.",
    ]
    combined = (
        (output / "evaluation-run.json").read_text(encoding="utf-8")
        + report
        + "\n".join(trace_lines)
        + json.dumps(result["artifact"])
    )
    for sentinel in sentinels:
        assert sentinel not in combined
    assert "local-stub-key" not in combined
    assert "sk-lf" not in combined
