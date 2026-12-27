import json
from pathlib import Path
from uuid import UUID, uuid4

import pytest

from scout.config import Settings
from scout.evaluation.dataset import LoadedDataset, LoadedQuestion
from scout.evaluation.errors import EvaluationError
from scout.evaluation.manual import apply_manual_review, canonical_claim_sha256
from scout.evaluation.runner import (
    LiveBudget,
    _evaluate_answers,
    _evaluate_single_answer,
    _manual_rows_for_question,
    run_evaluation,
)
from scout.evaluation.traces import TraceRecorder
from scout.rag import (
    ModelCallError,
    ReferenceAnswerModel,
    ValidatedCitation,
    ValidatedClaim,
    ValidatedDraft,
)
from tests.s08_support import (
    RecordingServer,
    ScriptedModel,
    make_eval_settings,
    make_passage,
    make_question,
    make_reference,
    openai_envelope,
    prepare_eval_workspace,
)

RUN_ID = UUID("aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee")
PASSAGE_QUOTE = "Python engineering experience is required."


def _draft_dict(chunk_id: object, quote: str) -> dict[str, object]:
    return {
        "outcome": "answered",
        "claims": [
            {
                "text": "The role requires Python engineering experience.",
                "status": "cited",
                "citations": [{"chunk_id": str(chunk_id), "quote": quote}],
            }
        ],
        "missing_evidence": [],
    }


def _mini_dataset(questions: tuple[LoadedQuestion, ...]) -> LoadedDataset:
    return LoadedDataset(
        schema_revision="scout-eval-dataset-v1",
        dataset_revision="test-mini",
        corpus_revision="s01-v1",
        corpus_digest="sha256:" + "0" * 64,
        basename="mini.json",
        sha256="f" * 64,
        questions=questions,
        counts={},
        split_counts={},
    )


def _live_settings(server: RecordingServer, **overrides):
    kwargs: dict[str, object] = {
        "_env_file": None,
        "mode": "live",
        "live_model_base_url": f"{server.base_url}/v1",
        "live_model_api_key": "local-stub-key",
        "live_model_id": "stub-model-1",
        "live_model_max_output_tokens": 1000,
        "live_model_max_cost_usd": 1.0,
        "live_model_chat_overhead_tokens": 64,
        "live_model_input_cost_per_mtok": 1.0,
        "live_model_output_cost_per_mtok": 1.0,
    }
    kwargs.update(overrides)
    return Settings(**kwargs)


def _budget(
    *,
    deadline_seconds: float = 300.0,
    calls_limit: int = 8,
    cost_ceiling: float = 1.0,
) -> LiveBudget:
    import time

    return LiveBudget(
        started=time.perf_counter(),
        deadline_seconds=deadline_seconds,
        calls_limit=calls_limit,
        cost_ceiling=cost_ceiling,
    )


async def test_reference_answer_answerable_and_refusal_paths() -> None:
    settings = make_eval_settings(
        "postgresql+asyncpg://scout:scout@127.0.0.1:55432/scout_test",
        Path("."),
    )
    passage = make_passage(
        quote=PASSAGE_QUOTE,
        char_start=0,
        char_end=len(PASSAGE_QUOTE),
    )
    reference = make_reference(
        source_id=passage.source_id,
        version_id=passage.version_id,
        char_start=0,
        char_end=len(PASSAGE_QUOTE),
        quote=PASSAGE_QUOTE,
    )
    question = make_question(
        question="What engineering experience is required?",
        references=(reference,),
    )
    row, fatal, draft = await _evaluate_single_answer(
        question,
        [passage],
        settings,
        ReferenceAnswerModel(),
        provider="reference",
        model_id="demo-extractive-v1",
        context_top_k=5,
        budget=None,
    )
    assert fatal is None
    assert draft is not None
    assert row["status"] == "ok"
    assert row["outcome"] == "answered"
    assert row["outcome_matches_expected"] is True
    assert row["claims_count"] == 1
    assert row["cited_claims"] == 1
    assert row["cited_claims_with_supported_citation"] == 1
    assert row["citations_attempted"] == 1
    assert row["citations_accepted"] == 1
    assert row["citations_rejected"] == 0
    assert row["fabricated_citations_final"] == 0
    assert row["final_accepted_citations"] == 1
    assert row["model_calls"] == 1
    assert row["validation_attempts"] == 0
    assert row["cost_estimate"] == 0.0

    unanswerable = make_question(
        question_id="q-refuse",
        question="Which quantum telescope observes exoplanets?",
        answerable=False,
        expected_outcome="insufficient_evidence",
        refusal_reason="not_in_corpus",
    )
    refused, fatal, draft = await _evaluate_single_answer(
        unanswerable,
        [passage],
        settings,
        ReferenceAnswerModel(),
        provider="reference",
        model_id="demo-extractive-v1",
        context_top_k=5,
        budget=None,
    )
    assert fatal is None
    assert draft is not None
    assert refused["status"] == "ok"
    assert refused["outcome"] == "insufficient_evidence"
    assert refused["outcome_matches_expected"] is True
    assert refused["correct_refusal"] is True
    assert refused["claims_count"] == 0
    assert refused["cited_claims"] == 0
    assert refused["final_accepted_citations"] == 0
    assert refused["fabricated_citations_final"] == 0
    assert refused["model_calls"] == 1
    assert refused["cost_estimate"] == 0.0

    unanswered = make_question(
        question_id="q-empty",
        question="Which quantum telescope observes exoplanets?",
        answerable=False,
        expected_outcome="insufficient_evidence",
        refusal_reason="not_in_corpus",
    )
    empty, fatal, draft = await _evaluate_single_answer(
        unanswered,
        [],
        settings,
        ReferenceAnswerModel(),
        provider="reference",
        model_id="demo-extractive-v1",
        context_top_k=5,
        budget=None,
    )
    assert fatal is None
    assert draft is None
    assert empty["status"] == "ok"
    assert empty["outcome"] == "insufficient_evidence"
    assert empty["correct_refusal"] is True
    assert empty["model_calls"] == 0
    assert empty["cost_estimate"] == 0.0


async def test_repair_success_failure_and_model_exception_not_repaired() -> None:
    settings = make_eval_settings(
        "postgresql+asyncpg://scout:scout@127.0.0.1:55432/scout_test",
        Path("."),
    )
    passage = make_passage(
        quote=PASSAGE_QUOTE,
        char_start=0,
        char_end=len(PASSAGE_QUOTE),
    )
    question = make_question(
        question="Python engineering experience?",
        references=(
            make_reference(
                source_id=passage.source_id,
                version_id=passage.version_id,
                char_start=0,
                char_end=len(PASSAGE_QUOTE),
                quote=PASSAGE_QUOTE,
            ),
        ),
    )
    bad_quote = "This quote is not in the passage."
    good = _draft_dict(passage.chunk_id, PASSAGE_QUOTE)
    bad = _draft_dict(passage.chunk_id, bad_quote)
    model = ScriptedModel([bad, good])
    row, fatal, draft = await _evaluate_single_answer(
        question,
        [passage],
        settings,
        model,
        provider="reference",
        model_id="demo-extractive-v1",
        context_top_k=5,
        budget=None,
    )
    assert fatal is None
    assert draft is not None
    assert row["status"] == "ok"
    assert row["model_calls"] == 2
    assert row["validation_attempts"] == 1
    assert row["validation_error_codes"] == ["quote_not_exact"]
    assert len(model.requests) == 2
    assert model.requests[1].repair_errors == ("quote_not_exact",)
    assert row["citations_attempted"] == 2
    assert row["citations_accepted"] == 1
    assert row["citations_rejected"] == 1
    assert row["fabricated_citations_final"] == 0

    model_fail = ScriptedModel([bad, bad])
    failed, fatal, draft = await _evaluate_single_answer(
        question,
        [passage],
        settings,
        model_fail,
        provider="reference",
        model_id="demo-extractive-v1",
        context_top_k=5,
        budget=None,
    )
    assert fatal is None
    assert draft is None
    assert failed["status"] == "failed"
    assert failed["error_code"] == "answer_invalid"
    assert failed["model_calls"] == 2
    assert failed["validation_attempts"] == 2
    assert failed["fabricated_citations_final"] == 1
    assert failed["citations_attempted"] == 2
    assert failed["citations_accepted"] == 0
    assert failed["citations_rejected"] == 2

    model_error = ScriptedModel([ModelCallError("model_rejected")])
    errored, fatal, draft = await _evaluate_single_answer(
        question,
        [passage],
        settings,
        model_error,
        provider="reference",
        model_id="demo-extractive-v1",
        context_top_k=5,
        budget=None,
    )
    assert fatal == "model_rejected"
    assert draft is None
    assert errored["status"] == "failed"
    assert errored["error_code"] == "model_rejected"
    assert errored["model_calls"] == 1
    assert len(model_error.requests) == 1
    assert errored["fabricated_citations_final"] == 0


def test_live_blocked_gate_reasons_without_provider_calls() -> None:
    question = make_question(question_id="q1", question="Python?")
    dataset = _mini_dataset((question,))
    candidate_map = {("hybrid", "q1"): [make_passage(quote=PASSAGE_QUOTE)]}
    called = False

    def factory(settings, provider, model_id):
        nonlocal called
        called = True
        raise AssertionError("blocked live run must not create model")

    import asyncio

    for settings, reason in (
        (
            Settings(
                _env_file=None,
                mode="demo",
                database_url="postgresql+asyncpg://scout:scout@127.0.0.1:55432/scout_test",
            ),
            "demo_mode",
        ),
        (
            Settings(
                _env_file=None,
                mode="live",
                database_url="postgresql+asyncpg://scout:scout@127.0.0.1:55432/scout_test",
                live_model_base_url="http://127.0.0.1:1/v1",
                live_model_id="stub-model",
            ),
            "live_model_unconfigured",
        ),
        (
            Settings(
                _env_file=None,
                mode="live",
                database_url="postgresql+asyncpg://scout:scout@127.0.0.1:55432/scout_test",
                live_model_base_url="http://127.0.0.1:1/v1",
                live_model_id="stub-model",
                live_model_api_key="local-stub-key",
                live_model_max_cost_usd=1.0,
            ),
            "live_cost_policy_unavailable",
        ),
    ):
        recorder = TraceRecorder(RUN_ID)
        answers, model_evaluation, manual_rows, run_status, error, _ = asyncio.run(
            _evaluate_answers(
                settings,
                dataset,
                candidate_map,
                answer_model="live",
                answer_strategy="hybrid",
                context_top_k=5,
                run_id=RUN_ID,
                model_factory=factory,
                recorder=recorder,
                collect_manual=False,
            )
        )
        assert called is False
        assert answers == {}
        assert manual_rows == []
        assert run_status == "incomplete"
        assert error == reason
        assert model_evaluation["live_model"]["status"] == "not_run"
        assert model_evaluation["live_model"]["reason"] == reason
        assert model_evaluation["live_model"]["requested"] is True
        assert model_evaluation["live_model"]["calls_made"] == 0
        assert model_evaluation["demo_reference"]["status"] == "not_run"
        assert "passed" not in json.dumps(model_evaluation)
        assert "passed" not in json.dumps([event.json_payload(RUN_ID) for event in recorder.events])


async def test_live_loopback_configured_success_and_model_evaluation_block() -> None:
    question = make_question(question_id="q1", question="Python engineering?")
    dataset = _mini_dataset((question,))
    passage = make_passage(
        quote=PASSAGE_QUOTE,
        char_start=0,
        char_end=len(PASSAGE_QUOTE),
    )
    candidate_map = {("hybrid", "q1"): [passage]}
    draft = _draft_dict(passage.chunk_id, PASSAGE_QUOTE)
    with RecordingServer([{"status": 200, "body": openai_envelope(draft)}]) as server:
        settings = _live_settings(server)
        recorder = TraceRecorder(RUN_ID)
        answers, model_evaluation, manual_rows, run_status, error, _ = await _evaluate_answers(
            settings,
            dataset,
            candidate_map,
            answer_model="live",
            answer_strategy="hybrid",
            context_top_k=5,
            run_id=RUN_ID,
            model_factory=lambda settings, provider, model_id: __import__(
                "scout.rag", fromlist=["default_answer_model_factory"]
            ).default_answer_model_factory(settings, provider, model_id),
            recorder=recorder,
            collect_manual=False,
        )
        assert run_status == "completed"
        assert error is None
        assert manual_rows == []
        assert set(answers) == {"live_model"}
        summary = answers["live_model"]["full"]["summary"]
        assert summary["questions_total"] == 1
        assert summary["failed_questions"] == 0
        assert summary["citations_accepted"] == 1
        assert summary["citations_attempted"] == 1
        assert summary["fabricated_citations_final"] == 0
        assert summary["cost_known"] is True
        assert summary["cost_estimate_total"] > 0
        live = model_evaluation["live_model"]
        assert live["status"] == "completed"
        assert live["reason"] is None
        assert live["requested"] is True
        assert live["configured"] is True
        assert live["calls_made"] == 1
        assert live["calls_limit"] == 2
        assert live["cost_known"] is True
        assert live["cost_spent_usd"] > 0
        assert live["deadline_ms"] == 300_000
        assert "passed" not in json.dumps(model_evaluation)
        assert len(server.records) == 1
        record = server.records[0]
        assert record["path"] == "/v1/chat/completions"
        assert record["headers"]["authorization"] == "Bearer local-stub-key"
        assert record["body"]["model"] == "stub-model-1"
        assert "local-stub-key" not in json.dumps(answers)
        assert "local-stub-key" not in json.dumps(model_evaluation)


async def test_live_answer_cost_sum_is_rounded_only_at_summary() -> None:
    questions = tuple(
        make_question(question_id=f"q{index}", question="Python engineering?") for index in range(5)
    )
    dataset = _mini_dataset(questions)
    passage = make_passage(
        quote=PASSAGE_QUOTE,
        char_start=0,
        char_end=len(PASSAGE_QUOTE),
    )
    candidate_map = {("hybrid", question.id): [passage] for question in questions}
    draft = _draft_dict(passage.chunk_id, PASSAGE_QUOTE)
    settings = Settings(
        _env_file=None,
        mode="live",
        database_url="postgresql+asyncpg://scout:scout@127.0.0.1:55432/scout_test",
        live_model_base_url="http://127.0.0.1:1/v1",
        live_model_api_key="local-stub-key",
        live_model_id="stub-model-1",
        live_model_max_output_tokens=1000,
        live_model_max_cost_usd=1.0,
        live_model_chat_overhead_tokens=64,
        live_model_input_cost_per_mtok=0.002,
        live_model_output_cost_per_mtok=0.002,
    )
    model = ScriptedModel([draft])
    recorder = TraceRecorder(RUN_ID)
    answers, model_evaluation, _, run_status, error, _ = await _evaluate_answers(
        settings,
        dataset,
        candidate_map,
        answer_model="live",
        answer_strategy="hybrid",
        context_top_k=5,
        run_id=RUN_ID,
        model_factory=lambda settings, provider, model_id: model,
        recorder=recorder,
        collect_manual=False,
    )
    assert run_status == "completed"
    assert error is None
    rows = answers["live_model"]["full"]["questions"]
    assert len(rows) == 5
    assert all(0 < row["cost_estimate"] < 1e-6 for row in rows)
    assert all(round(row["cost_estimate"], 6) == 0.0 for row in rows)
    summary = answers["live_model"]["full"]["summary"]
    assert summary["cost_estimate_total"] == round(sum(row["cost_estimate"] for row in rows), 6)
    assert summary["cost_estimate_total"] > 0
    assert model_evaluation["live_model"]["cost_spent_usd"] > 0


async def test_live_failure_after_paid_call_preserves_budget_and_rows() -> None:
    first = make_question(question_id="q1", question="Python engineering?")
    second = make_question(question_id="q2", question="Python engineering?")
    dataset = _mini_dataset((first, second))
    good_passage = make_passage(
        quote=PASSAGE_QUOTE,
        char_start=0,
        char_end=len(PASSAGE_QUOTE),
    )
    oversized_passage = make_passage(
        quote="x" * 4001,
        char_start=0,
        char_end=4001,
    )
    candidate_map = {
        ("hybrid", "q1"): [good_passage],
        ("hybrid", "q2"): [oversized_passage],
    }
    draft = _draft_dict(good_passage.chunk_id, PASSAGE_QUOTE)
    settings = Settings(
        _env_file=None,
        mode="live",
        database_url="postgresql+asyncpg://scout:scout@127.0.0.1:55432/scout_test",
        live_model_base_url="http://127.0.0.1:1/v1",
        live_model_api_key="local-stub-key",
        live_model_id="stub-model-1",
        live_model_max_output_tokens=1000,
        live_model_max_cost_usd=1.0,
        live_model_chat_overhead_tokens=64,
        live_model_input_cost_per_mtok=1.0,
        live_model_output_cost_per_mtok=1.0,
    )
    model = ScriptedModel([draft])
    recorder = TraceRecorder(RUN_ID)
    answers, model_evaluation, _, run_status, error, _ = await _evaluate_answers(
        settings,
        dataset,
        candidate_map,
        answer_model="live",
        answer_strategy="hybrid",
        context_top_k=5,
        run_id=RUN_ID,
        model_factory=lambda settings, provider, model_id: model,
        recorder=recorder,
        collect_manual=False,
    )
    assert run_status == "incomplete"
    assert error == "evaluation_coverage_incomplete"
    rows = answers["live_model"]["full"]["questions"]
    assert len(rows) == 2
    assert rows[0]["status"] == "ok"
    assert rows[0]["cost_estimate"] > 0
    assert rows[1]["status"] == "failed"
    assert rows[1]["error_code"] == "evaluation_coverage_incomplete"
    assert (
        answers["live_model"]["full"]["summary"]["refusal_target"]["target_status"] == "incomplete"
    )
    live = model_evaluation["live_model"]
    assert live["status"] == "failed"
    assert live["calls_made"] == 1
    assert live["cost_spent_usd"] > 0
    assert live["cost_known"] is True


async def test_live_loopback_unknown_usage_and_failure_stops_further_calls() -> None:
    question = make_question(question_id="q1", question="Python engineering?")
    passage = make_passage(
        quote=PASSAGE_QUOTE,
        char_start=0,
        char_end=len(PASSAGE_QUOTE),
    )
    draft = _draft_dict(passage.chunk_id, PASSAGE_QUOTE)
    with RecordingServer(
        [
            {
                "status": 200,
                "body": {
                    "choices": [
                        {
                            "message": {
                                "content": json.dumps(draft, ensure_ascii=False),
                            }
                        }
                    ],
                    "usage": {"prompt_tokens": "bad", "completion_tokens": None},
                },
            }
        ]
    ) as server:
        settings = _live_settings(server)
        budget = _budget()
        row, fatal, result = await _evaluate_single_answer(
            question,
            [passage],
            settings,
            __import__(
                "scout.rag", fromlist=["default_answer_model_factory"]
            ).default_answer_model_factory(settings, "live", "stub-model-1"),
            provider="live",
            model_id="stub-model-1",
            context_top_k=5,
            budget=budget,
        )
        assert fatal == "model_cost_unknown"
        assert result is None
        assert row["status"] == "failed"
        assert row["error_code"] == "model_cost_unknown"
        assert row["cost_estimate"] is None
        assert budget.cost_known is False
        assert budget.calls_used == 1

    questions = (
        make_question(question_id="q1", question="Python engineering?"),
        make_question(question_id="q2", question="Python engineering?"),
    )
    dataset = _mini_dataset(questions)
    candidate_map = {
        ("hybrid", "q1"): [passage],
        ("hybrid", "q2"): [passage],
    }
    model = ScriptedModel([ModelCallError("model_unavailable")])
    with RecordingServer([{}]) as server:
        settings = _live_settings(server)
        recorder = TraceRecorder(RUN_ID)
        answers, model_evaluation, _, run_status, error, _ = await _evaluate_answers(
            settings,
            dataset,
            candidate_map,
            answer_model="live",
            answer_strategy="hybrid",
            context_top_k=5,
            run_id=RUN_ID,
            model_factory=lambda settings, provider, model_id: model,
            recorder=recorder,
            collect_manual=False,
        )
        assert run_status == "incomplete"
        assert error == "model_unavailable"
        assert model_evaluation["live_model"]["status"] == "failed"
        assert model_evaluation["live_model"]["reason"] == "model_unavailable"
        assert model_evaluation["live_model"]["calls_made"] == 1
        assert len(model.requests) == 1
        assert answers["live_model"]["full"]["summary"]["questions_total"] == 1
        assert answers["live_model"]["full"]["questions"][0]["status"] == "failed"
        assert "passed" not in json.dumps(model_evaluation)


async def test_live_timeout_cost_and_call_limits_fail_closed() -> None:
    question = make_question(question_id="q1", question="Python engineering?")
    passage = make_passage(
        quote=PASSAGE_QUOTE,
        char_start=0,
        char_end=len(PASSAGE_QUOTE),
    )
    settings = Settings(
        _env_file=None,
        mode="live",
        database_url="postgresql+asyncpg://scout:scout@127.0.0.1:55432/scout_test",
        live_model_base_url="http://127.0.0.1:1/v1",
        live_model_api_key="local-stub-key",
        live_model_id="stub-model-1",
        live_model_max_cost_usd=1.0,
        live_model_chat_overhead_tokens=64,
        live_model_input_cost_per_mtok=1.0,
        live_model_output_cost_per_mtok=1.0,
    )
    model = ScriptedModel([_draft_dict(passage.chunk_id, PASSAGE_QUOTE)])
    row, fatal, _ = await _evaluate_single_answer(
        question,
        [passage],
        settings,
        model,
        provider="live",
        model_id="stub-model-1",
        context_top_k=5,
        budget=_budget(calls_limit=0),
    )
    assert fatal == "live_call_limit_exceeded"
    assert row["error_code"] == "live_call_limit_exceeded"
    assert row["model_calls"] == 0
    assert model.requests == []

    row, fatal, _ = await _evaluate_single_answer(
        question,
        [passage],
        settings,
        model,
        provider="live",
        model_id="stub-model-1",
        context_top_k=5,
        budget=_budget(cost_ceiling=0.0000001),
    )
    assert fatal == "live_cost_limit_exceeded"
    assert row["error_code"] == "live_cost_limit_exceeded"
    assert row["model_calls"] == 0
    assert model.requests == []

    row, fatal, _ = await _evaluate_single_answer(
        question,
        [passage],
        settings,
        model,
        provider="live",
        model_id="stub-model-1",
        context_top_k=5,
        budget=_budget(deadline_seconds=0.0),
    )
    assert fatal == "live_time_limit_exceeded"
    assert row["error_code"] == "live_time_limit_exceeded"
    assert row["model_calls"] == 0

    slow = ScriptedModel([ModelCallError("model_timeout")])
    row, fatal, _ = await _evaluate_single_answer(
        question,
        [passage],
        settings,
        slow,
        provider="live",
        model_id="stub-model-1",
        context_top_k=5,
        budget=_budget(),
    )
    assert fatal == "model_timeout"
    assert row["error_code"] == "model_timeout"
    assert row["model_calls"] == 1
    assert row["cost_estimate"] is None

    delayed = ScriptedModel([_draft_dict(passage.chunk_id, PASSAGE_QUOTE)], delay=0.2)
    row, fatal, _ = await _evaluate_single_answer(
        question,
        [passage],
        settings,
        delayed,
        provider="live",
        model_id="stub-model-1",
        context_top_k=5,
        budget=_budget(deadline_seconds=0.05),
    )
    assert fatal == "live_time_limit_exceeded"
    assert row["error_code"] == "live_time_limit_exceeded"
    assert row["model_calls"] == 1
    assert row["cost_estimate"] is None
    assert len(delayed.requests) == 1

    per_call_timeout = ScriptedModel([_draft_dict(passage.chunk_id, PASSAGE_QUOTE)], delay=0.2)
    short_timeout_settings = settings.model_copy(update={"answer_model_timeout_seconds": 0.01})
    row, fatal, _ = await _evaluate_single_answer(
        question,
        [passage],
        short_timeout_settings,
        per_call_timeout,
        provider="live",
        model_id="stub-model-1",
        context_top_k=5,
        budget=_budget(),
    )
    assert fatal == "model_timeout"
    assert row["error_code"] == "model_timeout"
    assert row["model_calls"] == 1
    assert row["cost_estimate"] is None
    assert len(per_call_timeout.requests) == 1


async def test_manual_review_opt_in_export_and_apply_validation(
    test_url: str, tmp_path: Path
) -> None:
    settings = make_eval_settings(test_url, tmp_path)
    await prepare_eval_workspace(settings)
    output = tmp_path / "run"
    manual_path = tmp_path / "manual-review.jsonl"
    result = await run_evaluation(
        settings,
        output_dir=output,
        run_id=RUN_ID,
        answer_model="demo",
        manual_review_out=manual_path,
    )
    assert result["exit_code"] == 0
    artifact = json.loads((output / "evaluation-run.json").read_text(encoding="utf-8"))
    assert artifact["manual_claim_support"] == {
        "status": "not_reviewed",
        "reviewed_claims": 0,
        "total_claims": artifact["answers"]["demo_reference"]["full"]["summary"]["claims_count"],
        "support_rate": None,
        "verdict_source": None,
    }
    raw_run = (output / "evaluation-run.json").read_text(encoding="utf-8")
    assert "claim_text" not in raw_run
    assert '"verdict"' not in raw_run
    lines = [
        json.loads(line)
        for line in manual_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert lines
    for line in lines:
        assert line["run_id"] == str(RUN_ID)
        assert line["dataset_sha256"] == artifact["dataset"]["sha256"]
        assert isinstance(line["claim_index"], int)
        assert line["verdict"] is None
        assert isinstance(line["claim_text"], str)
        assert isinstance(line["claim_sha256"], str) and len(line["claim_sha256"]) == 64
        assert "exact_verified" in line["citations"][0] if line["citations"] else True
    total_claims = len(lines)
    first = dict(lines[0])
    first["verdict"] = "supported"
    review_file = tmp_path / "review.jsonl"
    review_file.write_text(json.dumps(first) + "\n", encoding="utf-8")
    run_before = (output / "evaluation-run.json").read_bytes()
    duplicate = tmp_path / "duplicate.jsonl"
    duplicate.write_text('{"verdict":"unsupported",' + json.dumps(first)[1:], encoding="utf-8")
    with pytest.raises(EvaluationError) as duplicate_error:
        apply_manual_review(output / "evaluation-run.json", duplicate, tmp_path / "conflict.json")
    assert duplicate_error.value.code == "manual_review_invalid"
    review_before = review_file.read_bytes()
    for conflict_output in (output / "evaluation-run.json", review_file):
        with pytest.raises(EvaluationError) as conflict_error:
            apply_manual_review(output / "evaluation-run.json", review_file, conflict_output)
        assert conflict_error.value.code == "manual_review_invalid"
    assert (output / "evaluation-run.json").read_bytes() == run_before
    assert review_file.read_bytes() == review_before
    out_file = tmp_path / "reviewed.json"
    summary = apply_manual_review(output / "evaluation-run.json", review_file, out_file)
    assert summary["status"] == "partial" if total_claims > 1 else summary["status"] == "reviewed"
    assert summary["reviewed_claims"] == 1
    assert summary["total_claims"] == total_claims
    assert summary["support_rate"] == 1.0
    assert summary["verdict_source"] == "manual_review_file"
    reviewed = json.loads(out_file.read_text(encoding="utf-8"))
    assert reviewed["manual_claim_support"] == summary
    assert "passed" not in reviewed

    full_review = tmp_path / "full-review.jsonl"
    full_rows = []
    for index, line in enumerate(lines):
        row = dict(line)
        row["verdict"] = "supported" if index % 2 == 0 else "unsupported"
        full_rows.append(json.dumps(row))
    full_review.write_text("\n".join(full_rows) + "\n", encoding="utf-8")
    full_out = tmp_path / "full-reviewed.json"
    full_summary = apply_manual_review(output / "evaluation-run.json", full_review, full_out)
    assert full_summary["status"] == "reviewed"
    assert full_summary["reviewed_claims"] == total_claims
    assert full_summary["support_rate"] == round(
        sum(1 for index in range(total_claims) if index % 2 == 0) / total_claims, 6
    )

    first_line = lines[0]
    separator_text = first_line["claim_text"] + chr(0x2028) + "sep" + chr(0x2029)
    canonical_citations = [
        {
            "chunk_id": citation["chunk_id"],
            "quote": citation["quote"],
            "char_start": citation["char_start"],
            "char_end": citation["char_end"],
        }
        for citation in first_line["citations"]
    ]
    separator_hash = canonical_claim_sha256(
        first_line["question_id"],
        first_line["claim_index"],
        separator_text,
        first_line["status"],
        canonical_citations,
    )
    modified_artifact = json.loads((output / "evaluation-run.json").read_text(encoding="utf-8"))
    for row in modified_artifact["answers"]["demo_reference"]["full"]["questions"]:
        if row["question_id"] == first_line["question_id"]:
            row["claim_hashes"][first_line["claim_index"]] = separator_hash
            break
    modified_artifact_path = tmp_path / "separator-run.json"
    modified_artifact_path.write_text(json.dumps(modified_artifact), encoding="utf-8")
    separator_line = dict(first_line)
    separator_line["verdict"] = "supported"
    separator_line["claim_text"] = separator_text
    separator_line["claim_sha256"] = separator_hash
    separator_review = tmp_path / "separator-review.jsonl"
    separator_review.write_text(
        json.dumps(separator_line, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    assert chr(0x2028) in separator_review.read_text(encoding="utf-8")
    assert chr(0x2029) in separator_review.read_text(encoding="utf-8")
    separator_summary = apply_manual_review(
        modified_artifact_path,
        separator_review,
        tmp_path / "separator-reviewed.json",
    )
    assert separator_summary["reviewed_claims"] == 1
    assert separator_summary["status"] == ("partial" if total_claims > 1 else "reviewed")

    line_limit_review = tmp_path / "line-limit-review.jsonl"
    line_limit_review.write_bytes(b"\n" * 1999 + (json.dumps(first) + "\n").encode("utf-8"))
    line_limit_summary = apply_manual_review(
        output / "evaluation-run.json",
        line_limit_review,
        tmp_path / "line-limit-reviewed.json",
    )
    assert line_limit_summary["reviewed_claims"] == 1
    too_many_lines_review = tmp_path / "too-many-lines-review.jsonl"
    too_many_lines_review.write_bytes(b"\n" * 2000 + (json.dumps(first) + "\n").encode("utf-8"))
    with pytest.raises(EvaluationError) as line_limit_error:
        apply_manual_review(
            output / "evaluation-run.json",
            too_many_lines_review,
            tmp_path / "too-many-lines-out.json",
        )
    assert line_limit_error.value.code == "manual_review_invalid"
    padded_review = tmp_path / "padded-review.jsonl"
    padded_review.write_bytes((json.dumps(first) + " " * 1_100_000).encode("utf-8") + b"\n")
    padded_summary = apply_manual_review(
        output / "evaluation-run.json",
        padded_review,
        tmp_path / "padded-reviewed.json",
    )
    assert padded_summary["reviewed_claims"] == 1

    bad_cases: list[list[dict[str, object]]] = []
    bad_verdict = dict(lines[0])
    bad_verdict["verdict"] = "model_judged"
    bad_cases.append([bad_verdict])
    bad_index = dict(lines[0])
    bad_index["verdict"] = "supported"
    bad_index["claim_index"] = 999
    bad_cases.append([bad_index])
    bad_question = dict(lines[0])
    bad_question["verdict"] = "supported"
    bad_question["question_id"] = "q-unknown"
    bad_cases.append([bad_question])
    bad_run = dict(lines[0])
    bad_run["verdict"] = "supported"
    bad_run["run_id"] = str(uuid4())
    bad_cases.append([bad_run])
    duplicate = dict(lines[0])
    duplicate["verdict"] = "supported"
    bad_cases.append([duplicate, duplicate])
    bad_list_verdict = dict(lines[0])
    bad_list_verdict["verdict"] = ["supported"]
    bad_cases.append([bad_list_verdict])
    bad_dict_verdict = dict(lines[0])
    bad_dict_verdict["verdict"] = {"value": "supported"}
    bad_cases.append([bad_dict_verdict])
    bad_claim_hash = dict(lines[0])
    bad_claim_hash["verdict"] = "supported"
    bad_claim_hash["claim_sha256"] = "0" * 64
    bad_cases.append([bad_claim_hash])
    missing_claim_hash = dict(lines[0])
    missing_claim_hash["verdict"] = "supported"
    missing_claim_hash.pop("claim_sha256")
    bad_cases.append([missing_claim_hash])
    tampered_text = dict(lines[0])
    tampered_text["verdict"] = "supported"
    tampered_text["claim_text"] = f"{tampered_text['claim_text']} tampered"
    bad_cases.append([tampered_text])
    cited_line = next(line for line in lines if line["citations"])
    tampered_quote = dict(cited_line)
    tampered_quote["verdict"] = "supported"
    tampered_quote["citations"] = [dict(citation) for citation in cited_line["citations"]]
    tampered_quote["citations"][0]["quote"] += " tampered"
    bad_cases.append([tampered_quote])
    tampered_chunk = dict(cited_line)
    tampered_chunk["verdict"] = "supported"
    tampered_chunk["citations"] = [dict(citation) for citation in cited_line["citations"]]
    tampered_chunk["citations"][0]["char_start"] += 1
    bad_cases.append([tampered_chunk])
    for index, rows in enumerate(bad_cases):
        path = tmp_path / f"bad-{index}.jsonl"
        path.write_text("\n".join(json.dumps(row) for row in rows) + "\n", encoding="utf-8")
        with pytest.raises(EvaluationError) as error:
            apply_manual_review(
                output / "evaluation-run.json", path, tmp_path / f"bad-out-{index}.json"
            )
        assert error.value.code == "manual_review_invalid"

    tampered_artifact = json.loads((output / "evaluation-run.json").read_text(encoding="utf-8"))
    first_question = tampered_artifact["answers"]["demo_reference"]["full"]["questions"][0]
    original_hashes = first_question["claim_hashes"]
    assert len(original_hashes) == first_question["claims_count"] >= 1
    assert original_hashes[0] != "f" * 64
    first_question["claim_hashes"] = ["f" * 64] + original_hashes[1:]
    tampered_path = tmp_path / "tampered-run.json"
    tampered_path.write_text(json.dumps(tampered_artifact), encoding="utf-8")
    with pytest.raises(EvaluationError) as hash_error:
        apply_manual_review(tampered_path, review_file, tmp_path / "tampered-out.json")
    assert hash_error.value.code == "manual_review_invalid"


async def test_manual_review_rows_and_tiny_dataset_model_blocks() -> None:
    settings = make_eval_settings(
        "postgresql+asyncpg://scout:scout@127.0.0.1:55432/scout_test",
        Path("."),
    )
    passage = make_passage(
        quote=PASSAGE_QUOTE,
        char_start=0,
        char_end=len(PASSAGE_QUOTE),
    )
    question = make_question(
        question_id="q1",
        question="Python engineering?",
    )
    draft = ValidatedDraft(
        outcome="answered",
        claims=(
            ValidatedClaim(
                text=PASSAGE_QUOTE,
                status="cited",
                citations=(
                    ValidatedCitation(
                        chunk_id=passage.chunk_id,
                        quote=PASSAGE_QUOTE,
                        char_start=0,
                        char_end=len(PASSAGE_QUOTE),
                        page=None,
                        heading=None,
                        content_hash=passage.content_hash,
                        passage=passage,
                    ),
                ),
            ),
        ),
        missing_evidence=(),
        citations=(),
    )
    rows = _manual_rows_for_question(
        draft,
        question,
        run_id=RUN_ID,
        dataset_sha256="a" * 64,
    )
    assert len(rows) == 1
    assert rows[0]["claim_index"] == 0
    assert rows[0]["citations"][0]["quote"] == PASSAGE_QUOTE
    assert rows[0]["verdict"] is None

    dataset = _mini_dataset((question,))
    recorder = TraceRecorder(RUN_ID)
    answers, model_evaluation, manual_rows, run_status, error, _ = await _evaluate_answers(
        settings,
        dataset,
        {("hybrid", "q1"): [passage]},
        answer_model="none",
        answer_strategy="hybrid",
        context_top_k=5,
        run_id=RUN_ID,
        model_factory=lambda settings, provider, model_id: ReferenceAnswerModel(),
        recorder=recorder,
        collect_manual=False,
    )
    assert answers == {}
    assert manual_rows == []
    assert run_status == "completed"
    assert error is None
    assert model_evaluation["demo_reference"]["status"] == "not_run"
    assert model_evaluation["live_model"]["reason"] == "live_model_not_requested"
    assert "passed" not in json.dumps(model_evaluation)


def test_manual_review_export_matches_import_limits(tmp_path: Path, monkeypatch) -> None:
    from scout.evaluation import runner as runner_module
    from scout.evaluation.manual import MAX_REVIEW_FILE_BYTES, MAX_REVIEW_LINES

    assert MAX_REVIEW_FILE_BYTES > 1_048_576
    with pytest.raises(EvaluationError) as too_many:
        runner_module._write_manual_review(
            tmp_path / "too-many.jsonl", [{}] * (MAX_REVIEW_LINES + 1)
        )
    assert too_many.value.code == "manual_review_invalid"
    monkeypatch.setattr(runner_module, "MAX_REVIEW_FILE_BYTES", 32)
    with pytest.raises(EvaluationError) as too_large:
        runner_module._write_manual_review(
            tmp_path / "too-large.jsonl", [{"claim_text": "x" * 200}]
        )
    assert too_large.value.code == "manual_review_invalid"
    assert not (tmp_path / "too-large.jsonl").exists()


def test_demo_fatal_answer_returns_incomplete(monkeypatch) -> None:
    import asyncio

    from scout.evaluation import runner as runner_module

    question = make_question(question_id="q1", question="Python?")
    dataset = _mini_dataset((question,))
    candidate_map = {("hybrid", "q1"): [make_passage(quote=PASSAGE_QUOTE)]}

    async def fake_single(question, candidates, settings, model, **kwargs):
        row = runner_module._base_answer_row(question)
        row["error_code"] = "model_unavailable"
        return row, "model_unavailable", None

    monkeypatch.setattr(runner_module, "_evaluate_single_answer", fake_single)
    settings = make_eval_settings(
        "postgresql+asyncpg://scout:scout@127.0.0.1:55432/scout_test",
        Path("."),
    )
    answers, model_evaluation, manual_rows, run_status, error, _ = asyncio.run(
        _evaluate_answers(
            settings,
            dataset,
            candidate_map,
            answer_model="demo",
            answer_strategy="hybrid",
            context_top_k=5,
            run_id=RUN_ID,
            model_factory=lambda settings, provider, model_id: ReferenceAnswerModel(),
            recorder=TraceRecorder(RUN_ID),
            collect_manual=False,
        )
    )
    assert manual_rows == []
    assert run_status == "incomplete"
    assert error == "model_unavailable"
    assert model_evaluation["demo_reference"]["status"] == "failed"
    assert model_evaluation["demo_reference"]["failed_questions"] == 1
    assert model_evaluation["live_model"]["status"] == "not_run"
    assert (
        answers["demo_reference"]["full"]["summary"]["refusal_target"]["target_status"]
        == "incomplete"
    )
    assert answers["demo_reference"]["full"]["summary"]["failed_questions"] == 1
