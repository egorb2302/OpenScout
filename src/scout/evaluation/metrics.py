import json
import math
from typing import Any

from scout.rag import ValidatedCitation
from scout.search import Passage

from .dataset import LoadedQuestion, ResolvedReference


def spans_overlap(
    first_start: int,
    first_end: int,
    second_start: int,
    second_end: int,
) -> bool:
    return first_start < second_end and second_start < first_end


def candidate_hits_reference(passage: Passage, reference: ResolvedReference) -> bool:
    return (
        passage.source_id == reference.source_id
        and passage.version_id == reference.version_id
        and spans_overlap(
            passage.char_start,
            passage.char_end,
            reference.char_start,
            reference.char_end,
        )
    )


def question_retrieval_metrics(
    question: LoadedQuestion,
    candidates: list[Passage],
    *,
    recall_k: int = 5,
) -> dict[str, Any]:
    if not question.answerable:
        return {
            "recall_at_5": None,
            "reciprocal_rank": None,
            "first_relevant_rank": None,
            "reference_spans": [],
            "misses": [],
        }
    span_rows: list[dict[str, Any]] = []
    hit_count = 0
    first_rank: int | None = None
    misses: list[str] = []
    for reference in question.reference_spans:
        found_rank: int | None = None
        for index, passage in enumerate(candidates):
            if candidate_hits_reference(passage, reference):
                found_rank = index + 1
                break
        hit_at_5 = found_rank is not None and found_rank <= recall_k
        if hit_at_5:
            hit_count += 1
        else:
            misses.append(reference.span_id)
        if found_rank is not None and (first_rank is None or found_rank < first_rank):
            first_rank = found_rank
        span_rows.append(
            {
                "span_id": reference.span_id,
                "hit_at_5": hit_at_5,
                "first_rank": found_rank,
                "source_id": str(reference.source_id),
                "version_id": str(reference.version_id),
                "char_start": reference.char_start,
                "char_end": reference.char_end,
            }
        )
    total = len(question.reference_spans)
    recall_at_5 = hit_count / total if total else None
    reciprocal_rank = 1.0 / first_rank if first_rank is not None else 0.0
    return {
        "recall_at_5": recall_at_5,
        "reciprocal_rank": reciprocal_rank,
        "first_relevant_rank": first_rank,
        "reference_spans": span_rows,
        "misses": misses,
    }


def percentile_nearest_rank(samples: list[float], percentile: int) -> float | None:
    if not samples:
        return None
    ordered = sorted(samples)
    index = max(0, math.ceil((percentile / 100.0) * len(ordered)) - 1)
    return round(float(ordered[index]), 3)


def summarize_retrieval(
    rows: list[dict[str, Any]],
) -> dict[str, Any]:
    answerable = [row for row in rows if row["answerable"]]
    unanswerable = [row for row in rows if not row["answerable"]]
    recalls = [row["recall_at_5"] for row in answerable if row["recall_at_5"] is not None]
    reciprocal = [
        row["reciprocal_rank"] for row in answerable if row["reciprocal_rank"] is not None
    ]
    latencies = [row["latency_ms"] for row in rows if row.get("latency_ms") is not None]
    reference_total = sum(len(row["reference_spans"]) for row in answerable)
    reference_hit = sum(
        1 for row in answerable for span in row["reference_spans"] if span["hit_at_5"]
    )
    reference_hit_limit = sum(
        1 for row in answerable for span in row["reference_spans"] if span["first_rank"] is not None
    )
    first_rank_sum = sum(
        row["first_relevant_rank"] for row in answerable if row["first_relevant_rank"] is not None
    )
    recall_at_5 = sum(recalls) / len(answerable) if answerable else None
    mrr = sum(reciprocal) / len(answerable) if answerable else None
    return {
        "questions_total": len(rows),
        "answerable_questions": len(answerable),
        "unanswerable_questions": len(unanswerable),
        "reference_spans_total": reference_total,
        "reference_spans_hit_at_5": reference_hit,
        "reference_spans_hit_in_limit": reference_hit_limit,
        "first_rank_sum": first_rank_sum,
        "errors": sum(1 for row in rows if row.get("status") != "ok"),
        "recall_at_5": round(recall_at_5, 6) if recall_at_5 is not None else None,
        "mrr": round(mrr, 6) if mrr is not None else None,
        "latencies_ms": [round(float(item), 3) for item in latencies],
        "latency_count": len(latencies),
        "min_ms": round(min(latencies), 3) if latencies else None,
        "p50_ms": percentile_nearest_rank(latencies, 50),
        "p95_ms": percentile_nearest_rank(latencies, 95),
        "max_ms": round(max(latencies), 3) if latencies else None,
        "space_mix_violations": sum(
            1 for row in rows if int(row.get("space_mix_violation", 0)) > 0
        ),
        "workspace_mix_violations": sum(
            int(row.get("workspace_mix_violations", 0)) for row in rows
        ),
        "incompatible_skipped_total": sum(int(row.get("incompatible_skipped", 0)) for row in rows),
        "vector_spaces": sorted(
            {
                json.dumps(row.get("observed_vector_space"), sort_keys=True)
                for row in rows
                if row.get("observed_vector_space") is not None
            }
        ),
        "corpus_revisions": sorted(
            {
                str(row.get("observed_corpus_revision"))
                for row in rows
                if row.get("observed_corpus_revision") is not None
            }
        ),
        "cost_estimate_total": 0.0,
    }


def citation_overlaps_reference(
    citation: ValidatedCitation,
    references: tuple[ResolvedReference, ...],
) -> bool:
    passage = citation.passage
    for reference in references:
        if (
            passage.source_id == reference.source_id
            and passage.version_id == reference.version_id
            and spans_overlap(
                citation.char_start,
                citation.char_end,
                reference.char_start,
                reference.char_end,
            )
        ):
            return True
    return False


def summarize_answer_rows(rows: list[dict[str, Any]]) -> dict[str, Any]:
    unanswerable = [row for row in rows if not row["answerable"]]
    answerable = [row for row in rows if row["answerable"]]
    correct_refusals = sum(1 for row in unanswerable if row.get("correct_refusal"))
    answered_answerable = sum(
        1 for row in answerable if row.get("status") == "ok" and row.get("outcome") == "answered"
    )
    cited_claims_total = sum(int(row.get("cited_claims", 0)) for row in rows)
    cited_claims_supported = sum(
        int(row.get("cited_claims_with_supported_citation", 0)) for row in rows
    )
    citations_attempted = sum(int(row.get("citations_attempted", 0)) for row in rows)
    citations_accepted = sum(int(row.get("citations_accepted", 0)) for row in rows)
    citations_rejected = sum(int(row.get("citations_rejected", 0)) for row in rows)
    fabricated_final = sum(int(row.get("fabricated_citations_final", 0)) for row in rows)
    latencies = [row["latency_ms"] for row in rows if row.get("latency_ms") is not None]
    input_tokens = sum(int(row.get("input_tokens") or 0) for row in rows)
    output_tokens = sum(int(row.get("output_tokens") or 0) for row in rows)
    known_costs: list[float] = []
    costs_known = True
    for row in rows:
        value = row.get("cost_estimate")
        if value is None:
            costs_known = False
            break
        known_costs.append(float(value))
    cost_total: float | None = round(sum(known_costs), 6) if costs_known else None
    return {
        "questions_total": len(rows),
        "answerable_questions": len(answerable),
        "unanswerable_questions": len(unanswerable),
        "correct_refusals": correct_refusals,
        "refusal_rate": round(correct_refusals / len(unanswerable), 6) if unanswerable else None,
        "answered_answerable": answered_answerable,
        "answered_answerable_rate": (
            round(answered_answerable / len(answerable), 6) if answerable else None
        ),
        "outcome_matches_expected": sum(1 for row in rows if row.get("outcome_matches_expected")),
        "outcome_match_rate": (
            round(sum(1 for row in rows if row.get("outcome_matches_expected")) / len(rows), 6)
            if rows
            else None
        ),
        "failed_questions": sum(1 for row in rows if row.get("status") != "ok"),
        "errors": sum(1 for row in rows if row.get("status") != "ok"),
        "claims_count": sum(int(row.get("claims_count", 0)) for row in rows),
        "cited_claims": cited_claims_total,
        "citations_attempted": citations_attempted,
        "citations_accepted": citations_accepted,
        "citations_rejected": citations_rejected,
        "citation_validity_rate": (
            round(citations_accepted / citations_attempted, 6) if citations_attempted else None
        ),
        "fabricated_citations_final": fabricated_final,
        "citation_reference_overlap_rate": (
            round(cited_claims_supported / cited_claims_total, 6) if cited_claims_total else None
        ),
        "model_calls": sum(int(row.get("model_calls", 0)) for row in rows),
        "latency_count": len(latencies),
        "p50_ms": percentile_nearest_rank(latencies, 50),
        "p95_ms": percentile_nearest_rank(latencies, 95),
        "min_ms": round(min(latencies), 3) if latencies else None,
        "max_ms": round(max(latencies), 3) if latencies else None,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "cost_estimate_total": cost_total,
        "cost_known": cost_total is not None,
    }
