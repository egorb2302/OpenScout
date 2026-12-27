import asyncio
import json
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy.ext.asyncio import AsyncSession

from scout.config import Settings
from scout.db import build_engine, consistent_read_transaction
from scout.hybrid import (
    FUSED_CANDIDATE_LIMIT,
    FUSION_CONFIG,
    LEXICAL_CONFIG,
    RERANKER_CONFIG,
    SEARCH_STRATEGIES,
)
from scout.lexical import MAX_LEXICAL_QUERY_TERMS
from scout.limits import (
    MAX_EVALUATION_LIMIT,
    MAX_EVALUATION_LIVE_CALLS,
    MAX_EVALUATION_LIVE_DURATION_SECONDS,
    MAX_EVALUATION_TOP_K,
    MAX_QUOTE_CHARS,
    MAX_RETRIEVAL_CANDIDATES,
    MIN_EVALUATION_LIMIT,
)
from scout.rag import (
    LIVE_PROVIDER,
    RAG_PROMPT_REVISION,
    RAG_SCHEMA_REVISION,
    REFERENCE_MODEL_ID,
    REFERENCE_PROVIDER,
    AnswerModel,
    AnswerModelFactory,
    AnswerRequest,
    BudgetError,
    ModelCallError,
    ValidatedClaim,
    ValidatedDraft,
    build_messages,
    build_request_payload,
    default_answer_model_factory,
    is_repairable_validation,
    measure_provider_request,
    mode_for_strategy,
    parse_strict_json,
    request_fits,
    select_context,
    validate_answer_draft,
)
from scout.search import (
    Passage,
    SearchResult,
    empty_skipped,
    search_corpus,
)

from .dataset import LoadedDataset, LoadedQuestion
from .errors import EvaluationError
from .ids import EVALUATION_OWNER_ID, EVALUATION_WORKSPACE_ID
from .langfuse import disabled_trace_export
from .langfuse import export_langfuse as export_langfuse_event
from .manual import MAX_REVIEW_FILE_BYTES, MAX_REVIEW_LINES, canonical_claim_sha256
from .metrics import (
    citation_overlaps_reference,
    question_retrieval_metrics,
    summarize_answer_rows,
    summarize_retrieval,
)
from .traces import TRACE_SCHEMA_REVISION, TraceRecorder, atomic_write_bytes
from .workspace import EvaluationSnapshot, verify_evaluation_snapshot

ARTIFACT_SCHEMA_REVISION = "s08-evaluation-v1"
RETRIEVAL_STRATEGIES = ("vector", "lexical", "hybrid")
SPLITS = ("full", "dev", "held_out")
ANSWER_MODELS = ("demo", "live", "none")
RERANKERS = ("none", "local-coverage-v1")
REFUSAL_TARGET_PERCENT = 80


@dataclass
class LiveBudget:
    started: float
    deadline_seconds: float
    calls_limit: int
    cost_ceiling: float
    calls_used: int = 0
    cost_spent: float = 0.0
    cost_known: bool = True

    @property
    def elapsed_seconds(self) -> float:
        return time.perf_counter() - self.started

    @property
    def remaining_seconds(self) -> float:
        return self.deadline_seconds - self.elapsed_seconds

    @property
    def remaining_cost(self) -> float:
        return self.cost_ceiling - self.cost_spent

    @property
    def duration_ms(self) -> float:
        return round(self.elapsed_seconds * 1000.0, 3)


def _utc_now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def _stable_retrieval_config(config: dict[str, Any]) -> dict[str, Any]:
    lexical = config.get("lexical_config")
    stable_lexical: dict[str, Any] | None = None
    if isinstance(lexical, dict):
        stable_lexical = {
            key: value
            for key, value in lexical.items()
            if key not in {"query_term_count", "query_terms_truncated", "oversized_query_terms"}
        }
    return {
        "mode": config.get("mode"),
        "strategy": config.get("strategy"),
        "reranker": config.get("reranker"),
        "embedding_model": config.get("embedding_model"),
        "dimension": config.get("dimension"),
        "metric": config.get("metric"),
        "normalization": config.get("normalization"),
        "limit": config.get("limit"),
        "candidate_limit": config.get("candidate_limit"),
        "base_pool_limit": config.get("base_pool_limit"),
        "fused_candidate_limit": config.get("fused_candidate_limit"),
        "lexical_config": stable_lexical,
        "fusion": config.get("fusion"),
        "reranker_config": config.get("reranker_config"),
    }


def _expected_retrieval_config(
    strategy: str,
    reranker: str,
    limit: int,
    profile: dict[str, Any],
) -> dict[str, Any]:
    return {
        "mode": mode_for_strategy(strategy),
        "strategy": strategy,
        "reranker": reranker,
        "embedding_model": profile["embedding_model"],
        "dimension": profile["dimension"],
        "metric": profile["metric"],
        "normalization": profile["model_normalization"],
        "limit": limit,
        "candidate_limit": MAX_RETRIEVAL_CANDIDATES,
        "base_pool_limit": MAX_RETRIEVAL_CANDIDATES,
        "fused_candidate_limit": FUSED_CANDIDATE_LIMIT if strategy == "hybrid" else None,
        "lexical_config": {
            **LEXICAL_CONFIG,
            "query_term_limit": MAX_LEXICAL_QUERY_TERMS,
        },
        "fusion": FUSION_CONFIG if strategy == "hybrid" else None,
        "reranker_config": RERANKER_CONFIG if reranker != "none" else {"name": "none"},
    }


def _expected_vector_space(profile: dict[str, Any]) -> dict[str, Any]:
    return {
        "embedding_model": profile["embedding_model"],
        "dimension": profile["dimension"],
        "metric": profile["metric"],
        "normalization": profile["model_normalization"],
    }


def _validate_coverage(result: SearchResult, expected_sources: int) -> dict[str, int]:
    coverage = result.coverage
    skipped = coverage.get("skipped")
    if not isinstance(skipped, dict):
        raise EvaluationError("evaluation_coverage_incomplete")
    required_keys = set(empty_skipped())
    if set(skipped) != required_keys:
        raise EvaluationError("evaluation_coverage_incomplete")
    for value in skipped.values():
        if type(value) is not int or value != 0:
            raise EvaluationError("evaluation_coverage_incomplete")
    for key in ("allowed_sources", "searchable_sources", "matched_sources"):
        if coverage.get(key) != expected_sources:
            raise EvaluationError("evaluation_coverage_incomplete")
    return {str(key): int(value) for key, value in skipped.items()}


def _validate_candidates(
    candidates: list[Passage],
    snapshot: EvaluationSnapshot,
) -> int:
    workspace_mix = 0
    for candidate in candidates:
        version = snapshot.versions.get(candidate.version_id)
        if version is None or version.source_id != candidate.source_id:
            workspace_mix += 1
            continue
        if (
            candidate.generation_id != version.generation_id
            or candidate.index_config_id != snapshot.index_config_id
            or candidate.content_hash != version.content_hash
        ):
            raise EvaluationError("evaluation_snapshot_mismatch")
    return workspace_mix


def _retrieval_row(
    question: LoadedQuestion,
    result: SearchResult,
    snapshot: EvaluationSnapshot,
    strategy: str,
    limit: int,
    latency_ms: float,
    *,
    reranker: str = "none",
) -> dict[str, Any]:
    if result.reranker != reranker or result.strategy != strategy:
        raise EvaluationError("evaluation_snapshot_mismatch")
    expected_config = _expected_retrieval_config(
        strategy,
        reranker,
        limit,
        snapshot.index_profile,
    )
    observed_config = _stable_retrieval_config(result.retrieval_config)
    if result.corpus_revision != snapshot.snapshot_digest:
        raise EvaluationError("evaluation_snapshot_mismatch")
    expected_space = _expected_vector_space(snapshot.index_profile)
    if result.vector_space != expected_space:
        raise EvaluationError("evaluation_snapshot_mismatch")
    if observed_config != expected_config:
        raise EvaluationError("evaluation_snapshot_mismatch")
    expected_sources = len(snapshot.versions)
    skipped = _validate_coverage(result, expected_sources)
    workspace_mix = _validate_candidates(result.candidates, snapshot)
    metric = question_retrieval_metrics(question, result.candidates, recall_k=5)
    candidates_payload = [
        {
            "chunk_id": str(item.chunk_id),
            "source_id": str(item.source_id),
            "version_id": str(item.version_id),
            "generation_id": str(item.generation_id),
            "index_config_id": item.index_config_id,
            "rank": int(item.rank),
            "score": round(float(item.score), 6),
            "char_start": int(item.char_start),
            "char_end": int(item.char_end),
        }
        for item in result.candidates
    ]
    return {
        "question_id": question.id,
        "split": question.split,
        "answerable": question.answerable,
        "multi_source": question.multi_source,
        "strategy": strategy,
        "status": "ok",
        "error_code": None,
        "latency_ms": round(latency_ms, 3),
        "returned_count": len(result.candidates),
        "observed_corpus_revision": result.corpus_revision,
        "observed_vector_space": result.vector_space,
        "observed_config": observed_config,
        "observed_index_config_id": snapshot.index_config_id,
        "coverage": {
            "matched_sources": result.coverage.get("matched_sources"),
            "allowed_sources": result.coverage.get("allowed_sources"),
            "searchable_sources": result.coverage.get("searchable_sources"),
            "candidate_count": result.coverage.get("candidate_count"),
            "skipped": skipped,
        },
        "incompatible_skipped": skipped.get("incompatible_generation", 0),
        "space_mix_violation": 0,
        "workspace_mix_violations": workspace_mix,
        "candidates": candidates_payload,
        "reference_spans": metric["reference_spans"],
        "misses": metric["misses"],
        "recall_at_5": metric["recall_at_5"],
        "reciprocal_rank": metric["reciprocal_rank"],
        "first_relevant_rank": metric["first_relevant_rank"],
    }


async def _run_retrieval(
    session: AsyncSession,
    settings: Settings,
    dataset: LoadedDataset,
    *,
    reranker: str,
    limit: int,
    recorder: TraceRecorder,
) -> tuple[EvaluationSnapshot, dict[str, Any], dict[tuple[str, str], list[Passage]]]:
    snapshot = await verify_evaluation_snapshot(session, settings, dataset)
    candidate_map: dict[tuple[str, str], list[Passage]] = {}
    per_strategy: dict[str, Any] = {}
    for strategy in RETRIEVAL_STRATEGIES:
        rows: list[dict[str, Any]] = []
        for question in dataset.questions:
            started = time.perf_counter()
            result = await search_corpus(
                session,
                settings,
                EVALUATION_WORKSPACE_ID,
                EVALUATION_OWNER_ID,
                question.question,
                None,
                None,
                limit=limit,
                strategy=strategy,
                reranker=reranker,
                include_query_terms=False,
            )
            latency_ms = (time.perf_counter() - started) * 1000.0
            row = _retrieval_row(
                question, result, snapshot, strategy, limit, latency_ms, reranker=reranker
            )
            if row["workspace_mix_violations"] > 0:
                recorder.record(
                    "retrieval_completed",
                    question_id=question.id,
                    stage="retrieval",
                    strategy=strategy,
                    reranker=reranker,
                    split=question.split,
                    status="failed",
                    error_code="evaluation_workspace_mismatch",
                    duration_ms=row["latency_ms"],
                    counts={
                        "returned_count": row["returned_count"],
                        "workspace_mix_violations": row["workspace_mix_violations"],
                    },
                    ids={
                        "chunk_ids": [item["chunk_id"] for item in row["candidates"][:1]],
                    },
                )
                raise EvaluationError(
                    "evaluation_workspace_mismatch",
                    str(row["workspace_mix_violations"]),
                )
            rows.append(row)
            candidate_map[(strategy, question.id)] = result.candidates
            misses = row["misses"]
            recorder.record(
                "retrieval_completed",
                question_id=question.id,
                stage="retrieval",
                strategy=strategy,
                reranker=reranker,
                split=question.split,
                status="ok",
                duration_ms=row["latency_ms"],
                counts={
                    "returned_count": row["returned_count"],
                    "answerable": 1 if question.answerable else 0,
                    "reference_spans_total": len(row["reference_spans"]),
                    "reference_spans_hit_at_5": sum(
                        1 for span in row["reference_spans"] if span["hit_at_5"]
                    ),
                    "incompatible_skipped": row["incompatible_skipped"],
                    "space_mix_violation": row["space_mix_violation"],
                    "workspace_mix_violations": row["workspace_mix_violations"],
                },
                ids={
                    "chunk_ids": [item["chunk_id"] for item in row["candidates"][:1]],
                    "source_ids": [item["source_id"] for item in row["candidates"][:1]],
                    "version_ids": [item["version_id"] for item in row["candidates"][:1]],
                    "generation_ids": [item["generation_id"] for item in row["candidates"][:1]],
                    "span_ids": list(misses),
                },
            )
        split_payloads: dict[str, Any] = {}
        for split in SPLITS:
            filtered = rows if split == "full" else [row for row in rows if row["split"] == split]
            split_payloads[split] = {
                "summary": summarize_retrieval(filtered),
                "questions": filtered,
                "misses": [
                    {"question_id": row["question_id"], "span_ids": list(row["misses"])}
                    for row in filtered
                    if row["misses"]
                ],
            }
        per_strategy[strategy] = split_payloads
    return snapshot, per_strategy, candidate_map


def _raw_citation_counts(
    content: str,
    passages: tuple[Passage, ...],
) -> tuple[int, int, int]:
    parsed, parse_errors = parse_strict_json(content)
    if parse_errors or not isinstance(parsed, dict):
        return 0, 0, 0
    raw_claims = parsed.get("claims")
    if not isinstance(raw_claims, list):
        return 0, 0, 0
    by_id = {passage.chunk_id: passage for passage in passages}
    attempted = 0
    accepted = 0
    rejected = 0
    for raw_claim in raw_claims:
        if not isinstance(raw_claim, dict):
            continue
        raw_citations = raw_claim.get("citations")
        if not isinstance(raw_citations, list):
            continue
        for raw_citation in raw_citations:
            attempted += 1
            if not isinstance(raw_citation, dict) or set(raw_citation.keys()) != {
                "chunk_id",
                "quote",
            }:
                rejected += 1
                continue
            chunk_raw = raw_citation.get("chunk_id")
            quote = raw_citation.get("quote")
            if not isinstance(chunk_raw, str) or not isinstance(quote, str):
                rejected += 1
                continue
            try:
                chunk_id = UUID(chunk_raw)
            except ValueError:
                rejected += 1
                continue
            if (
                not quote
                or not quote.strip()
                or len(quote) > MAX_QUOTE_CHARS
                or "\x00" in quote
                or any(0xD800 <= ord(char) <= 0xDFFF for char in quote)
            ):
                rejected += 1
                continue
            passage = by_id.get(chunk_id)
            if passage is None:
                rejected += 1
                continue
            index = passage.quote.find(quote)
            if index < 0:
                rejected += 1
                continue
            start = passage.char_start + index
            end = start + len(quote)
            if start < passage.char_start or end > passage.char_end:
                rejected += 1
                continue
            accepted += 1
    return attempted, accepted, rejected


def _claim_sha256(question_id: str, claim_index: int, claim: ValidatedClaim) -> str:
    citations = [
        {
            "chunk_id": str(citation.chunk_id),
            "quote": citation.quote,
            "char_start": int(citation.char_start),
            "char_end": int(citation.char_end),
        }
        for citation in claim.citations
    ]
    return canonical_claim_sha256(
        question_id,
        claim_index,
        claim.text,
        claim.status,
        citations,
    )


def _manual_rows_for_question(
    draft: ValidatedDraft | None,
    question: LoadedQuestion,
    *,
    run_id: UUID,
    dataset_sha256: str,
) -> list[dict[str, Any]]:
    if draft is None:
        return []
    rows: list[dict[str, Any]] = []
    for index, claim in enumerate(draft.claims):
        rows.append(
            {
                "run_id": str(run_id),
                "dataset_sha256": dataset_sha256,
                "question_id": question.id,
                "split": question.split,
                "answerable": question.answerable,
                "claim_index": index,
                "claim_sha256": _claim_sha256(question.id, index, claim),
                "claim_text": claim.text,
                "status": claim.status,
                "citations": [
                    {
                        "chunk_id": str(citation.chunk_id),
                        "quote": citation.quote,
                        "char_start": int(citation.char_start),
                        "char_end": int(citation.char_end),
                        "exact_verified": True,
                    }
                    for citation in claim.citations
                ],
                "verdict": None,
            }
        )
    return rows


def _live_blocked_reason(settings: Settings, answer_model: str) -> str | None:
    if answer_model != "live":
        return None
    if settings.mode != "live":
        return "demo_mode"
    if not settings.live_model_configured:
        return "live_model_unconfigured"
    if not settings.live_cost_ceiling_configured:
        return "live_cost_policy_unavailable"
    return None


def _live_model_block(
    settings: Settings,
    answer_model: str,
    *,
    status: str,
    reason: str | None,
    calls_made: int,
    calls_limit: int,
    duration_ms: float,
    cost_spent_usd: float | None,
    cost_known: bool,
) -> dict[str, Any]:
    return {
        "requested": answer_model == "live",
        "configured": settings.live_model_configured,
        "mode": settings.mode,
        "provider": LIVE_PROVIDER,
        "model_id": settings.live_model_id,
        "status": status,
        "reason": reason,
        "calls_made": calls_made,
        "calls_limit": calls_limit,
        "duration_ms": round(duration_ms, 3),
        "deadline_ms": MAX_EVALUATION_LIVE_DURATION_SECONDS * 1000,
        "cost_ceiling_usd": settings.live_model_max_cost_usd,
        "cost_spent_usd": cost_spent_usd,
        "cost_known": cost_known,
    }


def _demo_model_block(status: str, rows: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "status": status,
        "simulated": True,
        "provider": REFERENCE_PROVIDER,
        "model_id": REFERENCE_MODEL_ID,
        "questions_evaluated": len(rows),
        "model_calls": sum(int(row.get("model_calls", 0)) for row in rows),
        "validation_attempts": sum(int(row.get("validation_attempts", 0)) for row in rows),
        "failed_questions": sum(1 for row in rows if row.get("status") != "ok"),
    }


def _base_answer_row(question: LoadedQuestion) -> dict[str, Any]:
    return {
        "question_id": question.id,
        "split": question.split,
        "answerable": question.answerable,
        "multi_source": question.multi_source,
        "expected_outcome": question.expected_outcome,
        "refusal_reason": question.refusal_reason,
        "status": "failed",
        "error_code": None,
        "outcome": None,
        "outcome_matches_expected": False,
        "correct_refusal": False,
        "selected_passages": 0,
        "model_calls": 0,
        "validation_attempts": 0,
        "validation_error_codes": [],
        "claims_count": 0,
        "claim_hashes": [],
        "cited_claims": 0,
        "cited_claims_with_supported_citation": 0,
        "citations_attempted": 0,
        "citations_accepted": 0,
        "citations_rejected": 0,
        "fabricated_citations_final": 0,
        "final_accepted_citations": 0,
        "input_tokens": 0,
        "output_tokens": 0,
        "cost_estimate": 0.0,
        "latency_ms": 0.0,
    }


def _complete_answer_row(
    row: dict[str, Any],
    question: LoadedQuestion,
    draft: ValidatedDraft | None,
    *,
    final_rejected: int,
) -> None:
    row["status"] = "ok" if draft is not None else "failed"
    if draft is None:
        row["error_code"] = row["error_code"] or "answer_invalid"
        row["fabricated_citations_final"] = final_rejected
        return
    row["outcome"] = draft.outcome
    row["claims_count"] = len(draft.claims)
    row["claim_hashes"] = [
        _claim_sha256(question.id, index, claim) for index, claim in enumerate(draft.claims)
    ]
    row["cited_claims"] = sum(1 for claim in draft.claims if claim.status == "cited")
    row["cited_claims_with_supported_citation"] = sum(
        1
        for claim in draft.claims
        if claim.status == "cited"
        and any(
            citation_overlaps_reference(citation, question.reference_spans)
            for citation in claim.citations
        )
    )
    row["final_accepted_citations"] = len(draft.citations)
    row["outcome_matches_expected"] = draft.outcome == question.expected_outcome
    row["correct_refusal"] = bool(
        not question.answerable
        and draft.outcome == "insufficient_evidence"
        and row["cited_claims"] == 0
        and row["final_accepted_citations"] == 0
    )
    row["fabricated_citations_final"] = final_rejected


def _budget_failure(
    row: dict[str, Any],
    started: float,
    code: str,
) -> tuple[dict[str, Any], str | None, ValidatedDraft | None]:
    row["status"] = "failed"
    row["error_code"] = code
    row["latency_ms"] = round((time.perf_counter() - started) * 1000.0, 3)
    return row, code, None


async def _evaluate_single_answer(
    question: LoadedQuestion,
    candidates: list[Passage],
    settings: Settings,
    model: AnswerModel,
    *,
    provider: str,
    model_id: str,
    context_top_k: int,
    budget: LiveBudget | None,
) -> tuple[dict[str, Any], str | None, ValidatedDraft | None]:
    row = _base_answer_row(question)
    started = time.perf_counter()
    if provider == LIVE_PROVIDER and budget is not None:
        if budget.remaining_seconds <= 0:
            return _budget_failure(row, started, "live_time_limit_exceeded")
        if budget.calls_used >= budget.calls_limit:
            return _budget_failure(row, started, "live_call_limit_exceeded")
        if budget.remaining_cost <= 0:
            return _budget_failure(row, started, "live_cost_limit_exceeded")
        if candidates:
            probe_messages = build_messages(question.question, (candidates[0],))
            probe_payload = build_request_payload(settings, model_id, probe_messages)
            try:
                probe_budget = measure_provider_request(
                    settings,
                    probe_payload,
                    budget.remaining_cost,
                    provider=LIVE_PROVIDER,
                )
            except BudgetError:
                return _budget_failure(row, started, "live_budget_unverifiable")
            if not request_fits(
                probe_budget,
                settings,
                budget.remaining_cost,
                provider=LIVE_PROVIDER,
            ):
                if (
                    probe_budget.reserved_cost_usd is not None
                    and probe_budget.reserved_cost_usd > budget.remaining_cost + 1e-12
                ):
                    return _budget_failure(row, started, "live_cost_limit_exceeded")
                return _budget_failure(row, started, "live_budget_unverifiable")
    skipped: dict[str, int] = {}
    remaining_cost = budget.remaining_cost if budget is not None else None
    selected, _, _, selection_error = select_context(
        settings,
        question.question,
        candidates,
        context_top_k,
        model_id=model_id,
        provider=provider,
        remaining_cost=remaining_cost,
        skipped=skipped,
    )
    if selection_error is not None:
        if provider == LIVE_PROVIDER:
            return _budget_failure(row, started, "live_context_budget_error")
        raise EvaluationError("evaluation_coverage_incomplete")
    if skipped:
        raise EvaluationError("evaluation_coverage_incomplete")
    selected_passages = tuple(item.passage for item in selected)
    row["selected_passages"] = len(selected_passages)
    if not selected_passages:
        row["status"] = "ok"
        row["outcome"] = "insufficient_evidence"
        row["claims_count"] = 0
        row["cited_claims"] = 0
        row["cited_claims_with_supported_citation"] = 0
        row["final_accepted_citations"] = 0
        row["outcome_matches_expected"] = question.expected_outcome == "insufficient_evidence"
        row["correct_refusal"] = bool(
            not question.answerable and question.expected_outcome == "insufficient_evidence"
        )
        row["fabricated_citations_final"] = 0
        row["latency_ms"] = round((time.perf_counter() - started) * 1000.0, 3)
        return row, None, None
    attempts = 0
    repair_errors: tuple[str, ...] = ()
    validation_attempts = 0
    validation_codes: set[str] = set()
    citations_attempted = 0
    citations_accepted = 0
    citations_rejected = 0
    input_tokens = 0
    output_tokens = 0
    cost_total = 0.0
    cost_known = True
    fatal_reason: str | None = None
    final_draft: ValidatedDraft | None = None
    final_rejected = 0
    while attempts < 2:
        attempts += 1
        request = AnswerRequest(
            question=question.question,
            passages=selected_passages,
            repair_errors=repair_errors,
        )
        if provider == LIVE_PROVIDER and budget is not None:
            if budget.remaining_seconds <= 0:
                fatal_reason = "live_time_limit_exceeded"
                break
            if budget.calls_used >= budget.calls_limit:
                fatal_reason = "live_call_limit_exceeded"
                break
            if budget.remaining_cost <= 0:
                fatal_reason = "live_cost_limit_exceeded"
                break
            messages = build_messages(
                question.question,
                selected_passages,
                repair_errors,
            )
            payload = build_request_payload(settings, model_id, messages)
            try:
                request_budget = measure_provider_request(
                    settings,
                    payload,
                    budget.remaining_cost,
                    provider=LIVE_PROVIDER,
                )
            except BudgetError:
                fatal_reason = "live_budget_unverifiable"
                break
            if not request_fits(
                request_budget,
                settings,
                budget.remaining_cost,
                provider=LIVE_PROVIDER,
            ):
                if (
                    request_budget.reserved_cost_usd is not None
                    and request_budget.reserved_cost_usd > budget.remaining_cost + 1e-12
                ):
                    fatal_reason = "live_cost_limit_exceeded"
                else:
                    fatal_reason = "live_budget_unverifiable"
                break
            timeout_seconds = min(settings.answer_model_timeout_seconds, budget.remaining_seconds)
            if timeout_seconds <= 0:
                fatal_reason = "live_time_limit_exceeded"
                break
            budget.calls_used += 1
            row["model_calls"] = int(row["model_calls"]) + 1
        else:
            timeout_seconds = settings.answer_model_timeout_seconds
            row["model_calls"] = int(row["model_calls"]) + 1
        try:
            async with asyncio.timeout(timeout_seconds):
                result = await model.generate(request, timeout_seconds)
        except ModelCallError as exc:
            fatal_reason = exc.code
            if provider == LIVE_PROVIDER and budget is not None:
                budget.cost_known = False
                cost_known = False
                if exc.code == "model_timeout" and budget.remaining_seconds <= 0:
                    fatal_reason = "live_time_limit_exceeded"
            break
        except TimeoutError:
            if provider == LIVE_PROVIDER and budget is not None:
                budget.cost_known = False
                cost_known = False
                fatal_reason = (
                    "live_time_limit_exceeded" if budget.remaining_seconds <= 0 else "model_timeout"
                )
            else:
                fatal_reason = "model_timeout"
            break
        except BudgetError:
            fatal_reason = (
                "live_budget_unverifiable" if provider == LIVE_PROVIDER else "internal_error"
            )
            break
        except Exception:
            fatal_reason = "model_unavailable"
            if provider == LIVE_PROVIDER and budget is not None:
                budget.cost_known = False
                cost_known = False
            break
        if provider == LIVE_PROVIDER and budget is not None:
            if (
                result.usage_state != "valid"
                or result.input_tokens is None
                or result.output_tokens is None
            ):
                budget.cost_known = False
                cost_known = False
                fatal_reason = "model_cost_unknown"
                break
            input_tokens += result.input_tokens
            output_tokens += result.output_tokens
            input_price = settings.live_model_input_cost_per_mtok
            output_price = settings.live_model_output_cost_per_mtok
            if input_price is None or output_price is None:
                budget.cost_known = False
                cost_known = False
                fatal_reason = "live_budget_unverifiable"
                break
            call_cost = (
                result.input_tokens * input_price / 1_000_000.0
                + result.output_tokens * output_price / 1_000_000.0
            )
            cost_total += call_cost
            budget.cost_spent += call_cost
            if budget.cost_spent > budget.cost_ceiling + 1e-9:
                fatal_reason = "live_cost_limit_exceeded"
                break
        else:
            if result.input_tokens is not None:
                input_tokens += result.input_tokens
            if result.output_tokens is not None:
                output_tokens += result.output_tokens
            cost_total = 0.0
        attempted, accepted, rejected = _raw_citation_counts(result.content, selected_passages)
        citations_attempted += attempted
        citations_accepted += accepted
        citations_rejected += rejected
        draft, errors = validate_answer_draft(result.content, selected_passages)
        if draft is None:
            validation_attempts += 1
            validation_codes.update(errors)
            if attempts == 1 and is_repairable_validation(errors):
                repair_errors = tuple(errors)
                final_rejected = rejected
                continue
            final_rejected = rejected
            final_draft = None
            break
        final_draft = draft
        final_rejected = rejected
        break
    row["validation_attempts"] = validation_attempts
    row["validation_error_codes"] = sorted(validation_codes)
    row["citations_attempted"] = citations_attempted
    row["citations_accepted"] = citations_accepted
    row["citations_rejected"] = citations_rejected
    row["input_tokens"] = input_tokens
    row["output_tokens"] = output_tokens
    row["cost_estimate"] = cost_total if cost_known else None
    row["error_code"] = fatal_reason
    if fatal_reason is not None:
        row["fabricated_citations_final"] = 0
        row["latency_ms"] = round((time.perf_counter() - started) * 1000.0, 3)
        return row, fatal_reason, None
    _complete_answer_row(row, question, final_draft, final_rejected=final_rejected)
    row["latency_ms"] = round((time.perf_counter() - started) * 1000.0, 3)
    return row, None, final_draft


def _answer_split_payloads(rows: list[dict[str, Any]], *, completed: bool = True) -> dict[str, Any]:
    payloads: dict[str, Any] = {}
    for split in SPLITS:
        filtered = rows if split == "full" else [row for row in rows if row["split"] == split]
        summary = summarize_answer_rows(filtered)
        if split == "full":
            count = summary["unanswerable_questions"]
            minimum = (count * REFUSAL_TARGET_PERCENT + 99) // 100
            if not completed:
                target_status = "incomplete"
            elif not count:
                target_status = "not_applicable"
            else:
                target_status = "met" if summary["correct_refusals"] >= minimum else "not_met"
            summary["refusal_target"] = {
                "minimum_correct_refusals": minimum,
                "target_status": target_status,
            }
        else:
            summary["refusal_target"] = None
        payloads[split] = {
            "summary": summary,
            "questions": filtered,
            "misses": [
                {
                    "question_id": row["question_id"],
                    "status": row["status"],
                    "error_code": row["error_code"],
                    "outcome": row["outcome"],
                    "expected_outcome": row["expected_outcome"],
                }
                for row in filtered
                if not row["outcome_matches_expected"] or row["status"] != "ok"
            ],
        }
    return payloads


async def _evaluate_answers(
    settings: Settings,
    dataset: LoadedDataset,
    candidate_map: dict[tuple[str, str], list[Passage]],
    *,
    answer_model: str,
    answer_strategy: str,
    context_top_k: int,
    run_id: UUID,
    model_factory: AnswerModelFactory,
    recorder: TraceRecorder,
    collect_manual: bool,
) -> tuple[
    dict[str, Any],
    dict[str, Any],
    list[dict[str, Any]],
    str,
    str | None,
    dict[str, Any] | None,
]:
    calls_limit = min(2 * len(dataset.questions), MAX_EVALUATION_LIVE_CALLS)
    manual_rows: list[dict[str, Any]] = []
    if answer_model == "none":
        model_evaluation = {
            "demo_reference": _demo_model_block("not_run", []),
            "live_model": _live_model_block(
                settings,
                answer_model,
                status="not_run",
                reason="live_model_not_requested",
                calls_made=0,
                calls_limit=calls_limit,
                duration_ms=0.0,
                cost_spent_usd=0.0,
                cost_known=True,
            ),
        }
        return {}, model_evaluation, manual_rows, "completed", None, None
    blocked_reason = _live_blocked_reason(settings, answer_model)
    if blocked_reason is not None:
        model_evaluation = {
            "demo_reference": _demo_model_block("not_run", []),
            "live_model": _live_model_block(
                settings,
                answer_model,
                status="not_run",
                reason=blocked_reason,
                calls_made=0,
                calls_limit=calls_limit,
                duration_ms=0.0,
                cost_spent_usd=0.0,
                cost_known=True,
            ),
        }
        return {}, model_evaluation, manual_rows, "incomplete", blocked_reason, None
    provider = LIVE_PROVIDER if answer_model == "live" else REFERENCE_PROVIDER
    model_id = (settings.live_model_id or "") if answer_model == "live" else REFERENCE_MODEL_ID
    model = model_factory(settings, provider, model_id)
    budget: LiveBudget | None = None
    if answer_model == "live":
        ceiling = settings.live_model_max_cost_usd
        if ceiling is None:
            model_evaluation = {
                "demo_reference": _demo_model_block("not_run", []),
                "live_model": _live_model_block(
                    settings,
                    answer_model,
                    status="not_run",
                    reason="live_cost_policy_unavailable",
                    calls_made=0,
                    calls_limit=calls_limit,
                    duration_ms=0.0,
                    cost_spent_usd=0.0,
                    cost_known=True,
                ),
            }
            return (
                {},
                model_evaluation,
                manual_rows,
                "incomplete",
                "live_cost_policy_unavailable",
                None,
            )
        budget = LiveBudget(
            started=time.perf_counter(),
            deadline_seconds=float(MAX_EVALUATION_LIVE_DURATION_SECONDS),
            calls_limit=calls_limit,
            cost_ceiling=ceiling,
        )
    rows: list[dict[str, Any]] = []
    fatal: str | None = None
    for question in dataset.questions:
        candidates = candidate_map[(answer_strategy, question.id)]
        try:
            row, fatal_reason, final_draft = await _evaluate_single_answer(
                question,
                candidates,
                settings,
                model,
                provider=provider,
                model_id=model_id,
                context_top_k=context_top_k,
                budget=budget,
            )
        except EvaluationError as exc:
            if answer_model != "live" or budget is None:
                raise
            row = _base_answer_row(question)
            row["error_code"] = exc.code
            fatal_reason = exc.code
            final_draft = None
        rows.append(row)
        if collect_manual and final_draft is not None:
            manual_rows.extend(
                _manual_rows_for_question(
                    final_draft,
                    question,
                    run_id=run_id,
                    dataset_sha256=dataset.sha256,
                )
            )
        recorder.record(
            "answer_completed",
            question_id=question.id,
            stage="answer",
            strategy=answer_strategy,
            split=question.split,
            status=row["status"],
            error_code=row["error_code"],
            duration_ms=row["latency_ms"],
            counts={
                "answerable": 1 if question.answerable else 0,
                "selected_passages": row["selected_passages"],
                "claims_count": row["claims_count"],
                "citations_count": row["citations_attempted"],
                "valid_citations_count": row["citations_accepted"],
                "model_calls": row["model_calls"],
                "validation_attempts": row["validation_attempts"],
                "errors": 0 if row["status"] == "ok" else 1,
            },
            ids={
                "chunk_ids": [str(item.chunk_id) for item in candidates[:1]],
            },
            outcome=row["outcome"] or "failed",
            validation_error_codes=row["validation_error_codes"],
        )
        if fatal_reason is not None:
            fatal = fatal_reason
            break
    model_key = "live_model" if answer_model == "live" else "demo_reference"
    answers = {model_key: _answer_split_payloads(rows, completed=fatal is None)}
    if answer_model == "live" and budget is not None:
        if fatal is None:
            live_block = _live_model_block(
                settings,
                answer_model,
                status="completed",
                reason=None,
                calls_made=budget.calls_used,
                calls_limit=calls_limit,
                duration_ms=budget.duration_ms,
                cost_spent_usd=round(budget.cost_spent, 6) if budget.cost_known else None,
                cost_known=budget.cost_known,
            )
            model_evaluation = {
                "demo_reference": _demo_model_block("not_run", []),
                "live_model": live_block,
            }
            return answers, model_evaluation, manual_rows, "completed", None, None
        live_block = _live_model_block(
            settings,
            answer_model,
            status="failed",
            reason=fatal,
            calls_made=budget.calls_used,
            calls_limit=calls_limit,
            duration_ms=budget.duration_ms,
            cost_spent_usd=round(budget.cost_spent, 6) if budget.cost_known else None,
            cost_known=budget.cost_known,
        )
        model_evaluation = {
            "demo_reference": _demo_model_block("not_run", []),
            "live_model": live_block,
        }
        return answers, model_evaluation, manual_rows, "incomplete", fatal, None
    if fatal is not None:
        model_evaluation = {
            "demo_reference": _demo_model_block("failed", rows),
            "live_model": _live_model_block(
                settings,
                answer_model,
                status="not_run",
                reason="live_model_not_requested",
                calls_made=0,
                calls_limit=calls_limit,
                duration_ms=0.0,
                cost_spent_usd=0.0,
                cost_known=True,
            ),
        }
        return answers, model_evaluation, manual_rows, "incomplete", fatal, None
    model_evaluation = {
        "demo_reference": _demo_model_block("completed", rows),
        "live_model": _live_model_block(
            settings,
            answer_model,
            status="not_run",
            reason="live_model_not_requested",
            calls_made=0,
            calls_limit=calls_limit,
            duration_ms=0.0,
            cost_spent_usd=0.0,
            cost_known=True,
        ),
    }
    return answers, model_evaluation, manual_rows, "completed", None, None


def _manual_support_default(total_claims: int) -> dict[str, Any]:
    return {
        "status": "not_reviewed",
        "reviewed_claims": 0,
        "total_claims": total_claims,
        "support_rate": None,
        "verdict_source": None,
    }


def _corpus_block(
    dataset: LoadedDataset,
    snapshot: EvaluationSnapshot | None,
) -> dict[str, Any]:
    if snapshot is None:
        return {
            "evaluation_workspace_id": str(EVALUATION_WORKSPACE_ID),
            "owner_id": str(EVALUATION_OWNER_ID),
            "corpus_revision": dataset.corpus_revision,
            "corpus_digest": dataset.corpus_digest,
            "snapshot_digest": None,
            "index_profile": None,
            "vector_spaces": [],
            "versions_count": 0,
        }
    vector_spaces = sorted(
        {json.dumps(_expected_vector_space(snapshot.index_profile), sort_keys=True)}
    )
    return {
        "evaluation_workspace_id": str(EVALUATION_WORKSPACE_ID),
        "owner_id": str(EVALUATION_OWNER_ID),
        "corpus_revision": dataset.corpus_revision,
        "corpus_digest": dataset.corpus_digest,
        "snapshot_digest": snapshot.snapshot_digest,
        "index_profile": snapshot.index_profile,
        "vector_spaces": vector_spaces,
        "versions_count": len(snapshot.versions),
    }


def _config_block(
    settings: Settings,
    *,
    answer_model: str,
    answer_strategy: str,
    reranker: str,
    limit: int,
    context_top_k: int,
    langfuse_requested: bool,
) -> dict[str, Any]:
    return {
        "schema_revision": ARTIFACT_SCHEMA_REVISION,
        "trace_schema_revision": TRACE_SCHEMA_REVISION,
        "prompt_revision": RAG_PROMPT_REVISION,
        "rag_schema_revision": RAG_SCHEMA_REVISION,
        "strategies": list(RETRIEVAL_STRATEGIES),
        "retrieval_limit": limit,
        "reranker": reranker,
        "answer_model": answer_model,
        "answer_strategy": answer_strategy,
        "context_top_k": context_top_k,
        "reference_provider": REFERENCE_PROVIDER,
        "reference_model_id": REFERENCE_MODEL_ID,
        "live_provider": LIVE_PROVIDER,
        "live_model_id": settings.live_model_id,
        "simulated": answer_model == "demo",
        "mode": settings.mode,
        "langfuse_export_requested": langfuse_requested,
    }


def _dataset_block(dataset: LoadedDataset) -> dict[str, Any]:
    return {
        "dataset_revision": dataset.dataset_revision,
        "schema_revision": dataset.schema_revision,
        "basename": dataset.basename,
        "sha256": dataset.sha256,
        "corpus_revision": dataset.corpus_revision,
        "corpus_digest": dataset.corpus_digest,
        "counts": dataset.counts,
        "split_counts": dataset.split_counts,
    }


def _build_artifact(
    *,
    run_id: UUID,
    created_at: str,
    run_status: str,
    errors: list[str],
    dataset: LoadedDataset,
    corpus: dict[str, Any],
    config: dict[str, Any],
    retrieval: dict[str, Any],
    answers: dict[str, Any],
    model_evaluation: dict[str, Any],
    manual_claim_support: dict[str, Any],
    trace_export: dict[str, Any],
) -> dict[str, Any]:
    return {
        "schema_revision": ARTIFACT_SCHEMA_REVISION,
        "run_id": str(run_id),
        "created_at": created_at,
        "run_status": run_status,
        "errors": errors,
        "dataset": _dataset_block(dataset),
        "corpus": corpus,
        "config": config,
        "retrieval": retrieval,
        "answers": answers,
        "model_evaluation": model_evaluation,
        "manual_claim_support": manual_claim_support,
        "trace_export": trace_export,
    }


def _render_report(artifact: dict[str, Any]) -> str:
    lines = [
        "# Scout S08 evaluation report",
        "",
        "Scope: deterministic synthetic `s01-v1` corpus evaluation; diagnostic evidence only, "
        "not a labor-market or production quality claim. Statuses, raw counts and target statuses "
        "are authoritative; no binary verdict field is emitted.",
        "",
        f"- Run id: `{artifact['run_id']}`",
        f"- Created at: `{artifact['created_at']}`",
        f"- Run status: `{artifact['run_status']}`",
        f"- Errors: `{json.dumps(artifact['errors'])}`",
        "",
        "## Dataset",
        "",
        f"- Dataset revision: `{artifact['dataset']['dataset_revision']}`",
        f"- Schema revision: `{artifact['dataset']['schema_revision']}`",
        f"- File basename: `{artifact['dataset']['basename']}`",
        f"- SHA-256: `{artifact['dataset']['sha256']}`",
        f"- Corpus revision/digest: `{artifact['dataset']['corpus_revision']}` / "
        f"`{artifact['dataset']['corpus_digest']}`",
        f"- Counts: `{json.dumps(artifact['dataset']['counts'], sort_keys=True)}`",
        f"- Split counts: `{json.dumps(artifact['dataset']['split_counts'], sort_keys=True)}`",
        "",
        "## Corpus snapshot",
        "",
        f"- Evaluation workspace id: `{artifact['corpus']['evaluation_workspace_id']}`",
        f"- Snapshot digest: `{artifact['corpus']['snapshot_digest']}`",
        f"- Index profile: `{json.dumps(artifact['corpus']['index_profile'], sort_keys=True)}`",
        f"- Versions: `{artifact['corpus']['versions_count']}`",
        "",
        "## Configuration",
        "",
    ]
    config_json = json.dumps(artifact["config"], ensure_ascii=False, indent=2, sort_keys=True)
    lines.extend([f"```json\n{config_json}\n```", ""])
    if artifact["retrieval"]:
        lines.extend(["## Retrieval", ""])
        for strategy, splits in artifact["retrieval"].items():
            lines.append(f"### {strategy}")
            lines.append("")
            lines.append(
                "| Split | Questions | Answerable | Reference spans | Hit@5 | Recall@5 | MRR | "
                "Errors | p50 ms | p95 ms | Space mix | Workspace mix |"
            )
            lines.append("|---|---|---|---|---|---|---|---|---|---|---|---|")
            for split in SPLITS:
                summary = splits[split]["summary"]
                lines.append(
                    f"| {split} | {summary['questions_total']} | "
                    f"{summary['answerable_questions']} | {summary['reference_spans_total']} | "
                    f"{summary['reference_spans_hit_at_5']} | {summary['recall_at_5']} | "
                    f"{summary['mrr']} | {summary['errors']} | {summary['p50_ms']} | "
                    f"{summary['p95_ms']} | {summary['space_mix_violations']} | "
                    f"{summary['workspace_mix_violations']} |"
                )
            misses = splits["full"]["misses"]
            lines.append("")
            lines.append(
                "Full-split misses: "
                + (
                    ", ".join(
                        f"`{item['question_id']}`:{','.join(item['span_ids'])}" for item in misses
                    )
                    or "none"
                )
            )
            lines.append("")
    if artifact["answers"]:
        lines.extend(["## Answers", ""])
        for model_name, splits in artifact["answers"].items():
            lines.append(f"### {model_name}")
            lines.append("")
            lines.append(
                "| Split | Questions | Failed | Correct refusals | Refusal rate | "
                "Answered answerable | Outcome match | Claims | Attempted citations | "
                "Accepted | Rejected | Fabricated final | Citation validity | "
                "Reference overlap | p50 ms | p95 ms | Cost USD |"
            )
            lines.append("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
            for split in SPLITS:
                summary = splits[split]["summary"]
                lines.append(
                    f"| {split} | {summary['questions_total']} | "
                    f"{summary['failed_questions']} | {summary['correct_refusals']} | "
                    f"{summary['refusal_rate']} | {summary['answered_answerable']} | "
                    f"{summary['outcome_matches_expected']} | {summary['claims_count']} | "
                    f"{summary['citations_attempted']} | {summary['citations_accepted']} | "
                    f"{summary['citations_rejected']} | "
                    f"{summary['fabricated_citations_final']} | "
                    f"{summary['citation_validity_rate']} | "
                    f"{summary['citation_reference_overlap_rate']} | "
                    f"{summary['p50_ms']} | {summary['p95_ms']} | "
                    f"{summary['cost_estimate_total']} |"
                )
            target = splits["full"]["summary"]["refusal_target"]
            lines.append("")
            lines.append(f"Full refusal target: `{json.dumps(target, sort_keys=True)}`")
            lines.append("")
    lines.extend(["## Model evaluation", ""])
    model_json = json.dumps(
        artifact["model_evaluation"], ensure_ascii=False, indent=2, sort_keys=True
    )
    lines.extend([f"```json\n{model_json}\n```", ""])
    manual_json = json.dumps(artifact["manual_claim_support"], indent=2, sort_keys=True)
    trace_json = json.dumps(artifact["trace_export"], indent=2, sort_keys=True)
    lines.extend(
        [
            "## Manual claim support",
            "",
            f"```json\n{manual_json}\n```",
            "",
            "## Trace export",
            "",
            f"```json\n{trace_json}\n```",
            "",
        ]
    )
    return "\n".join(lines) + "\n"


def _write_artifacts(
    output_dir: Path,
    artifact: dict[str, Any],
    recorder: TraceRecorder,
) -> None:
    atomic_write_bytes(
        output_dir / "evaluation-run.json",
        (
            json.dumps(
                artifact,
                ensure_ascii=False,
                indent=2,
                sort_keys=True,
                allow_nan=False,
            )
            + "\n"
        ).encode("utf-8"),
    )
    atomic_write_bytes(
        output_dir / "evaluation-report.md",
        _render_report(artifact).encode("utf-8"),
    )
    atomic_write_bytes(output_dir / "traces.jsonl", recorder.jsonl_bytes())


def _validate_run_arguments(
    *,
    limit: int,
    context_top_k: int,
    answer_model: str,
    answer_strategy: str,
    reranker: str,
) -> None:
    if not (MIN_EVALUATION_LIMIT <= limit <= MAX_EVALUATION_LIMIT):
        raise EvaluationError("validation_error")
    if not (1 <= context_top_k <= MAX_EVALUATION_TOP_K):
        raise EvaluationError("validation_error")
    if answer_model not in ANSWER_MODELS:
        raise EvaluationError("validation_error")
    if answer_strategy not in SEARCH_STRATEGIES:
        raise EvaluationError("validation_error")
    if reranker not in RERANKERS:
        raise EvaluationError("validation_error")


def _langfuse_requested(settings: Settings, export_langfuse: bool) -> bool:
    return bool(settings.langfuse_enabled or export_langfuse)


def _write_manual_review(path: Path, rows: list[dict[str, Any]]) -> None:
    if len(rows) > MAX_REVIEW_LINES:
        raise EvaluationError("manual_review_invalid")
    payload = (
        "\n".join(
            json.dumps(row, ensure_ascii=False, sort_keys=True, allow_nan=False) for row in rows
        )
        + ("\n" if rows else "")
    ).encode("utf-8")
    if len(payload) > MAX_REVIEW_FILE_BYTES:
        raise EvaluationError("manual_review_invalid")
    atomic_write_bytes(path, payload)


def _resolved_dataset_path(dataset_path: Path | None) -> Path:
    try:
        if dataset_path is None:
            from .dataset import DATASET_FILE

            return (Path(__file__).resolve().parent / "data" / DATASET_FILE).resolve()
        return dataset_path.resolve()
    except OSError:
        raise EvaluationError("evaluation_dataset_invalid") from None


def _validate_output_paths(
    output_dir: Path,
    manual_review_out: Path | None,
    dataset_path: Path | None,
) -> None:
    dataset_resolved = _resolved_dataset_path(dataset_path)
    try:
        output_resolved = output_dir.resolve()
        artifact_paths = {
            (output_dir / name).resolve()
            for name in ("evaluation-run.json", "evaluation-report.md", "traces.jsonl")
        }
        target = manual_review_out.resolve() if manual_review_out is not None else None
    except OSError:
        raise EvaluationError("validation_error") from None
    try:
        for candidate in (output_resolved, *output_resolved.parents):
            if candidate.exists() and not candidate.is_dir():
                raise EvaluationError("validation_error")
        for artifact_path in artifact_paths:
            if artifact_path.exists() and not artifact_path.is_file():
                raise EvaluationError("validation_error")
    except OSError:
        raise EvaluationError("validation_error") from None
    if (
        dataset_resolved == output_resolved
        or dataset_resolved in artifact_paths
        or (target is not None and target == dataset_resolved)
    ):
        raise EvaluationError("validation_error")
    if target is None:
        return
    try:
        for parent in target.parents:
            if parent.exists() and not parent.is_dir():
                raise EvaluationError("validation_error")
    except OSError:
        raise EvaluationError("validation_error") from None
    if (
        target == output_resolved
        or target in artifact_paths
        or output_resolved.is_relative_to(target)
    ):
        raise EvaluationError("validation_error")
    if any(target.is_relative_to(artifact) for artifact in artifact_paths):
        raise EvaluationError("validation_error")
    if target.exists() and target.is_dir():
        raise EvaluationError("validation_error")


async def run_evaluation(
    settings: Settings,
    *,
    output_dir: Path,
    dataset_path: Path | None = None,
    run_id: UUID | None = None,
    answer_model: str = "demo",
    answer_strategy: str = "hybrid",
    reranker: str = "none",
    limit: int = MAX_EVALUATION_LIMIT,
    context_top_k: int = MAX_EVALUATION_TOP_K,
    export_langfuse: bool = False,
    manual_review_out: Path | None = None,
    model_factory: AnswerModelFactory = default_answer_model_factory,
) -> dict[str, Any]:
    from .dataset import load_dataset

    _validate_run_arguments(
        limit=limit,
        context_top_k=context_top_k,
        answer_model=answer_model,
        answer_strategy=answer_strategy,
        reranker=reranker,
    )
    _validate_output_paths(output_dir, manual_review_out, dataset_path)
    effective_run_id = run_id or uuid4()
    created_at = _utc_now()
    dataset = load_dataset(dataset_path)
    langfuse_requested = _langfuse_requested(settings, export_langfuse)
    if langfuse_requested and not settings.langfuse_configured:
        raise EvaluationError("langfuse_config_invalid")
    config_block = _config_block(
        settings,
        answer_model=answer_model,
        answer_strategy=answer_strategy,
        reranker=reranker,
        limit=limit,
        context_top_k=context_top_k,
        langfuse_requested=langfuse_requested,
    )
    recorder = TraceRecorder(effective_run_id)
    recorder.record(
        "run_started",
        stage="run",
        status="started",
        counts={"questions_total": len(dataset.questions)},
    )
    calls_limit = min(2 * len(dataset.questions), MAX_EVALUATION_LIVE_CALLS)
    default_model_evaluation = {
        "demo_reference": _demo_model_block("not_run", []),
        "live_model": _live_model_block(
            settings,
            answer_model,
            status="not_run",
            reason="live_model_not_requested",
            calls_made=0,
            calls_limit=calls_limit,
            duration_ms=0.0,
            cost_spent_usd=0.0,
            cost_known=True,
        ),
    }
    snapshot: EvaluationSnapshot | None = None
    retrieval: dict[str, Any] = {}
    answers: dict[str, Any] = {}
    model_evaluation = default_model_evaluation
    manual_rows: list[dict[str, Any]] = []
    manual_support = _manual_support_default(0)
    run_status = "completed"
    errors: list[str] = []
    exit_code = 0
    fatal_error_code: str | None = None
    failure_workspace_mix = 0
    candidate_map: dict[tuple[str, str], list[Passage]] = {}
    engine = build_engine(settings.database_url)
    try:
        async with (
            AsyncSession(engine, expire_on_commit=False) as session,
            consistent_read_transaction(session),
        ):
            snapshot, retrieval, candidate_map = await _run_retrieval(
                session,
                settings,
                dataset,
                reranker=reranker,
                limit=limit,
                recorder=recorder,
            )
    except EvaluationError as exc:
        run_status = "failed"
        errors = [exc.code]
        exit_code = 2
        fatal_error_code = exc.code
        if exc.code == "evaluation_workspace_mismatch" and exc.detail and exc.detail.isdigit():
            failure_workspace_mix = int(exc.detail)
        snapshot = None
        retrieval = {}
        candidate_map = {}
    finally:
        await engine.dispose()
    if fatal_error_code is None:
        try:
            (
                answers,
                model_evaluation,
                manual_rows,
                answer_run_status,
                answer_error,
                _,
            ) = await _evaluate_answers(
                settings,
                dataset,
                candidate_map,
                answer_model=answer_model,
                answer_strategy=answer_strategy,
                context_top_k=context_top_k,
                run_id=effective_run_id,
                model_factory=model_factory,
                recorder=recorder,
                collect_manual=manual_review_out is not None,
            )
            if answer_run_status != "completed":
                run_status = answer_run_status
                exit_code = 2
                if answer_error:
                    errors = [answer_error]
            total_claims = 0
            if answers:
                for split_payloads in answers.values():
                    for row in split_payloads["full"]["questions"]:
                        total_claims += int(row.get("claims_count", 0))
            manual_support = _manual_support_default(total_claims)
        except EvaluationError as exc:
            run_status = "failed"
            errors = [exc.code]
            exit_code = 2
            fatal_error_code = exc.code
            retrieval = {}
            answers = {}
            manual_rows = []
            total_claims = 0
            manual_support = _manual_support_default(total_claims)
    if run_status == "completed":
        recorder.record(
            "run_completed",
            stage="run",
            status="completed",
            counts={"questions_total": len(dataset.questions), "errors": 0},
        )
    else:
        failure_counts: dict[str, int] = {
            "questions_total": len(dataset.questions),
            "errors": len(errors) or 1,
        }
        if failure_workspace_mix > 0:
            failure_counts["workspace_mix_violations"] = failure_workspace_mix
        recorder.record(
            "run_failed",
            stage="run",
            status=run_status,
            error_code=errors[0] if errors else "internal_error",
            counts=failure_counts,
        )
    trace_export: dict[str, Any]
    if langfuse_requested:
        try:
            trace_export = await export_langfuse_event(
                settings,
                effective_run_id,
                recorder.events,
            )
        except EvaluationError as exc:
            trace_export = {
                "enabled": True,
                "status": "failed",
                "reason": "langfuse_export_error",
                "events": len(recorder.events),
                "http_status": None,
                "error_code": exc.code,
            }
    else:
        trace_export = disabled_trace_export(
            len(recorder.events),
            reason="langfuse_disabled",
        )
    artifact = _build_artifact(
        run_id=effective_run_id,
        created_at=created_at,
        run_status=run_status,
        errors=errors,
        dataset=dataset,
        corpus=_corpus_block(dataset, snapshot),
        config=config_block,
        retrieval=retrieval,
        answers=answers,
        model_evaluation=model_evaluation,
        manual_claim_support=manual_support,
        trace_export=trace_export,
    )
    _write_artifacts(output_dir, artifact, recorder)
    if manual_review_out is not None and run_status == "completed":
        _write_manual_review(manual_review_out, manual_rows)
    return {
        "exit_code": exit_code,
        "run_status": run_status,
        "run_id": str(effective_run_id),
        "error_code": errors[0] if errors else None,
        "artifact": artifact,
        "trace_events": len(recorder.events),
    }
