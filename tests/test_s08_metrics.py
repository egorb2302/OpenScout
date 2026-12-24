from scout.evaluation.metrics import (
    citation_overlaps_reference,
    percentile_nearest_rank,
    question_retrieval_metrics,
    summarize_answer_rows,
    summarize_retrieval,
)
from scout.rag import ValidatedCitation
from tests.s08_support import make_passage, make_question, make_reference


def test_recall_mrr_four_question_macro_example_and_misses() -> None:
    source_a = "11111111-1111-4111-8111-111111111111"
    version_a = "22222222-2222-4222-8222-222222222222"
    passage_rank_1 = make_passage(
        source_id=source_a,
        version_id=version_a,
        quote="Python engineering experience is required.",
        char_start=10,
        char_end=48,
        rank=1,
    )
    ref_rank1 = make_reference(
        source_id=passage_rank_1.source_id,
        version_id=passage_rank_1.version_id,
        char_start=10,
        char_end=48,
    )
    question1 = make_question(question_id="q1", references=(ref_rank1,))
    result1 = question_retrieval_metrics(question1, [passage_rank_1])
    assert result1["recall_at_5"] == 1.0
    assert result1["reciprocal_rank"] == 1.0
    assert result1["misses"] == []

    passage_ref_a = make_passage(
        source_id=passage_rank_1.source_id,
        version_id=passage_rank_1.version_id,
        quote="SQL reporting and dashboard automation.",
        char_start=100,
        char_end=138,
        rank=1,
    )
    passage_ref_b = make_passage(
        source_id=passage_rank_1.source_id,
        version_id=passage_rank_1.version_id,
        quote="Second requirement span target.",
        char_start=200,
        char_end=231,
        rank=2,
    )
    ref_a = make_reference(
        span_id="a",
        source_id=passage_ref_a.source_id,
        version_id=passage_ref_a.version_id,
        char_start=100,
        char_end=138,
    )
    ref_b = make_reference(
        span_id="b",
        source_id=passage_ref_a.source_id,
        version_id=passage_ref_a.version_id,
        char_start=500,
        char_end=540,
    )
    question2 = make_question(question_id="q2", references=(ref_a, ref_b))
    result2 = question_retrieval_metrics(question2, [passage_ref_a, passage_ref_b])
    assert result2["recall_at_5"] == 0.5
    assert result2["first_relevant_rank"] == 1
    assert result2["reciprocal_rank"] == 1.0
    assert result2["misses"] == ["b"]

    filler = [
        make_passage(
            source_id=passage_rank_1.source_id,
            version_id=passage_rank_1.version_id,
            quote=f"Filler passage number {index}.",
            char_start=1000 + index * 50,
            char_end=1000 + index * 50 + 24,
            rank=index + 1,
        )
        for index in range(5)
    ]
    rank6_target = make_passage(
        source_id=passage_rank_1.source_id,
        version_id=passage_rank_1.version_id,
        quote="Late target passage.",
        char_start=2000,
        char_end=2020,
        rank=6,
    )
    ref_late = make_reference(
        source_id=rank6_target.source_id,
        version_id=rank6_target.version_id,
        char_start=2000,
        char_end=2020,
    )
    question3 = make_question(question_id="q3", references=(ref_late,))
    result3 = question_retrieval_metrics(question3, [*filler, rank6_target])
    assert result3["recall_at_5"] == 0.0
    assert result3["first_relevant_rank"] == 6
    assert result3["reciprocal_rank"] == 1 / 6
    assert result3["misses"] == ["s1"]

    question4 = make_question(
        question_id="q4",
        answerable=False,
        expected_outcome="insufficient_evidence",
        refusal_reason="not_in_corpus",
    )
    result4 = question_retrieval_metrics(question4, [passage_rank_1])
    assert result4["recall_at_5"] is None
    assert result4["reciprocal_rank"] is None
    rows = [
        {"answerable": True, "latency_ms": 1.0, "status": "ok", **result1},
        {"answerable": True, "latency_ms": 2.0, "status": "ok", **result2},
        {"answerable": True, "latency_ms": 3.0, "status": "ok", **result3},
        {"answerable": False, "latency_ms": 4.0, "status": "ok", **result4},
    ]
    summary = summarize_retrieval(rows)
    assert summary["answerable_questions"] == 3
    assert summary["unanswerable_questions"] == 1
    assert summary["reference_spans_total"] == 4
    assert summary["reference_spans_hit_at_5"] == 2
    assert summary["reference_spans_hit_in_limit"] == 3
    assert summary["first_rank_sum"] == 8
    assert summary["recall_at_5"] == 0.5
    assert summary["mrr"] == 0.722222
    assert summary["errors"] == 0
    assert summary["cost_estimate_total"] == 0.0


def test_hit_requires_overlap_not_touching_edges_and_chunk_windows() -> None:
    source_id = "11111111-1111-4111-8111-111111111111"
    version_id = "22222222-2222-4222-8222-222222222222"
    reference = make_reference(
        source_id=source_id,
        version_id=version_id,
        char_start=100,
        char_end=150,
    )
    question = make_question(references=(reference,))
    touching_before = make_passage(
        source_id=source_id,
        version_id=version_id,
        char_start=50,
        char_end=100,
        quote="x" * 50,
    )
    touching_after = make_passage(
        source_id=source_id,
        version_id=version_id,
        char_start=150,
        char_end=200,
        quote="y" * 50,
    )
    assert question_retrieval_metrics(question, [touching_before, touching_after])["misses"] == [
        "s1"
    ]
    overlapping_window = make_passage(
        source_id=source_id,
        version_id=version_id,
        char_start=120,
        char_end=180,
        quote="z" * 60,
    )
    hit = question_retrieval_metrics(question, [overlapping_window])
    assert hit["recall_at_5"] == 1.0
    assert hit["first_relevant_rank"] == 1


def test_percentile_nearest_rank_and_summary_mix_counters() -> None:
    assert percentile_nearest_rank([], 50) is None
    assert percentile_nearest_rank([50.0, 10.0, 30.0, 20.0, 40.0], 50) == 30.0
    assert percentile_nearest_rank([50.0, 10.0, 30.0, 20.0, 40.0], 95) == 50.0
    assert percentile_nearest_rank([1.0], 50) == 1.0
    rows = [
        {
            "answerable": False,
            "status": "ok",
            "latency_ms": 10.0,
            "reference_spans": [],
            "space_mix_violation": 0,
            "workspace_mix_violations": 0,
            "incompatible_skipped": 0,
            "observed_vector_space": {"embedding_model": "local-hash-v1"},
            "observed_corpus_revision": "sha256:aaa",
        },
        {
            "answerable": False,
            "status": "ok",
            "latency_ms": 20.0,
            "reference_spans": [],
            "space_mix_violation": 1,
            "workspace_mix_violations": 2,
            "incompatible_skipped": 3,
            "observed_vector_space": {"embedding_model": "local-hash-v1"},
            "observed_corpus_revision": "sha256:bbb",
        },
        {
            "answerable": False,
            "status": "error",
            "latency_ms": 30.0,
            "reference_spans": [],
            "space_mix_violation": 0,
            "workspace_mix_violations": 0,
            "incompatible_skipped": 0,
            "observed_vector_space": None,
            "observed_corpus_revision": None,
        },
    ]
    summary = summarize_retrieval(rows)
    assert summary["latencies_ms"] == [10.0, 20.0, 30.0]
    assert summary["p50_ms"] == 20.0
    assert summary["p95_ms"] == 30.0
    assert summary["min_ms"] == 10.0
    assert summary["max_ms"] == 30.0
    assert summary["space_mix_violations"] == 1
    assert summary["workspace_mix_violations"] == 2
    assert summary["incompatible_skipped_total"] == 3
    assert summary["errors"] == 1
    assert summary["recall_at_5"] is None
    assert summary["mrr"] is None
    assert summary["corpus_revisions"] == ["sha256:aaa", "sha256:bbb"]
    assert len(summary["vector_spaces"]) == 1


def test_citation_reference_overlap_uses_exact_offsets() -> None:
    source_id = "11111111-1111-4111-8111-111111111111"
    version_id = "22222222-2222-4222-8222-222222222222"
    passage = make_passage(
        source_id=source_id,
        version_id=version_id,
        char_start=50,
        char_end=150,
        quote="q" * 100,
    )
    reference = make_reference(
        source_id=source_id,
        version_id=version_id,
        char_start=100,
        char_end=120,
    )
    citation = ValidatedCitation(
        chunk_id=passage.chunk_id,
        quote="x" * 30,
        char_start=90,
        char_end=120,
        page=None,
        heading=None,
        content_hash=passage.content_hash,
        passage=passage,
    )
    assert citation_overlaps_reference(citation, (reference,)) is True
    edge = ValidatedCitation(
        chunk_id=passage.chunk_id,
        quote="x" * 50,
        char_start=50,
        char_end=100,
        page=None,
        heading=None,
        content_hash=passage.content_hash,
        passage=passage,
    )
    assert citation_overlaps_reference(edge, (reference,)) is False


def test_summarize_answer_rows_rates_refusals_and_cost_unknown() -> None:
    base = {
        "answerable": True,
        "status": "ok",
        "outcome": "answered",
        "expected_outcome": "answered",
        "outcome_matches_expected": True,
        "correct_refusal": False,
        "claims_count": 2,
        "cited_claims": 2,
        "cited_claims_with_supported_citation": 1,
        "citations_attempted": 3,
        "citations_accepted": 2,
        "citations_rejected": 1,
        "fabricated_citations_final": 0,
        "model_calls": 1,
        "latency_ms": 10.0,
        "input_tokens": 100,
        "output_tokens": 20,
        "cost_estimate": 0.0,
    }
    rows = [
        dict(base),
        {
            **base,
            "answerable": False,
            "status": "ok",
            "outcome": "insufficient_evidence",
            "expected_outcome": "insufficient_evidence",
            "outcome_matches_expected": True,
            "correct_refusal": True,
            "claims_count": 0,
            "cited_claims": 0,
            "cited_claims_with_supported_citation": 0,
            "citations_attempted": 0,
            "citations_accepted": 0,
            "citations_rejected": 0,
            "latency_ms": 20.0,
            "cost_estimate": 0.0,
        },
        {
            **base,
            "status": "failed",
            "outcome": None,
            "outcome_matches_expected": False,
            "claims_count": 0,
            "cited_claims": 0,
            "cited_claims_with_supported_citation": 0,
            "citations_attempted": 2,
            "citations_accepted": 1,
            "citations_rejected": 1,
            "fabricated_citations_final": 1,
            "model_calls": 2,
            "latency_ms": 30.0,
            "cost_estimate": None,
        },
    ]
    summary = summarize_answer_rows(rows)
    assert summary["questions_total"] == 3
    assert summary["answerable_questions"] == 2
    assert summary["unanswerable_questions"] == 1
    assert summary["correct_refusals"] == 1
    assert summary["refusal_rate"] == 1.0
    assert summary["answered_answerable"] == 1
    assert summary["outcome_matches_expected"] == 2
    assert summary["failed_questions"] == 1
    assert summary["citations_attempted"] == 5
    assert summary["citations_accepted"] == 3
    assert summary["citations_rejected"] == 2
    assert summary["citation_validity_rate"] == 0.6
    assert summary["fabricated_citations_final"] == 1
    assert summary["citation_reference_overlap_rate"] == 0.5
    assert summary["p50_ms"] == 20.0
    assert summary["p95_ms"] == 30.0
    assert summary["cost_known"] is False
    assert summary["cost_estimate_total"] is None
