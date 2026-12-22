import hashlib
from dataclasses import dataclass
from typing import Any

from scout.lexical import (
    analyze_text,
    query_terms,
    searchable_heading,
    span_from_payload,
)

RRF_K = 60
RRF_WEIGHTS = {"vector": 1.0, "lexical": 1.0}
BASE_POOL_LIMIT = 20
FUSED_CANDIDATE_LIMIT = 10
VECTOR_RETRIEVAL_MODE = "vector-exact-v1"
LEXICAL_RETRIEVAL_MODE = "lexical-fts-v1"
HYBRID_RETRIEVAL_MODE = "hybrid-rrf-v1"
HYBRID_RRF_MODE = "rrf-k60-v1"
LOCAL_RERANKER_NAME = "local-coverage-v1"
RERANKER_NAMES = ("none", LOCAL_RERANKER_NAME)
SEARCH_STRATEGIES = ("vector", "lexical", "hybrid")
RERANKER_WEIGHT_COVERAGE = 0.60
RERANKER_WEIGHT_PHRASE = 0.25
RERANKER_WEIGHT_HEADING = 0.15
LEXICAL_CONFIG = {
    "dictionary": "simple",
    "normalization": "scout-lexical-v1",
    "ranking": "ts_rank_cd_norm32",
}
FUSION_CONFIG = {"method": "rrf", "k": RRF_K, "weights": dict(RRF_WEIGHTS)}
RERANKER_CONFIG = {
    "name": LOCAL_RERANKER_NAME,
    "weights": {
        "term_coverage": RERANKER_WEIGHT_COVERAGE,
        "phrase_hit": RERANKER_WEIGHT_PHRASE,
        "heading_coverage": RERANKER_WEIGHT_HEADING,
    },
}


@dataclass(frozen=True, slots=True)
class RankedCandidate:
    passage: Any
    score: float
    rank: int
    diagnostics: dict[str, Any]


def empty_signal() -> dict[str, float | int | None]:
    return {"rank": None, "score": None}


def candidate_diagnostics() -> dict[str, Any]:
    return {
        "vector": None,
        "lexical": None,
        "hybrid": None,
        "reranker": None,
        "final": empty_signal(),
    }


def _copy_signal(value: Any) -> dict[str, Any] | None:
    return dict(value) if isinstance(value, dict) else None


def copy_diagnostics(value: dict[str, Any]) -> dict[str, Any]:
    return {
        "vector": _copy_signal(value.get("vector")),
        "lexical": _copy_signal(value.get("lexical")),
        "hybrid": _copy_signal(value.get("hybrid")),
        "reranker": _copy_signal(value.get("reranker")),
        "final": dict(value.get("final") or empty_signal()),
    }


def finalize_candidate(
    passage: Any,
    score: float,
    rank: int,
    diagnostics: dict[str, Any],
) -> RankedCandidate:
    payload = copy_diagnostics(diagnostics)
    payload["final"] = {"rank": rank, "score": score}
    return RankedCandidate(passage=passage, score=score, rank=rank, diagnostics=payload)


def rrf_fuse(
    vector: list[Any],
    lexical: list[Any],
    *,
    k: int = RRF_K,
    weights: dict[str, float] | None = None,
    base_pool_limit: int = BASE_POOL_LIMIT,
    fused_candidate_limit: int = FUSED_CANDIDATE_LIMIT,
) -> list[RankedCandidate]:
    weight_map = dict(RRF_WEIGHTS if weights is None else weights)
    vector_list = list(vector[:base_pool_limit])
    lexical_list = list(lexical[:base_pool_limit])
    by_chunk: dict[Any, dict[str, Any]] = {}
    for name, items in (("vector", vector_list), ("lexical", lexical_list)):
        for index, passage in enumerate(items, start=1):
            entry = by_chunk.setdefault(
                passage.chunk_id,
                {
                    "passage": passage,
                    "vector": None,
                    "lexical": None,
                },
            )
            rank = int(getattr(passage, "rank", index) or index)
            score = float(getattr(passage, "score", 0.0) or 0.0)
            entry[name] = {"rank": rank, "score": score, "passage": passage}
    scored: list[tuple[float, str, Any, dict[str, Any]]] = []
    for chunk_id, entry in by_chunk.items():
        rrf_score = 0.0
        if entry["vector"] is not None:
            rrf_score += weight_map.get("vector", 0.0) / (k + int(entry["vector"]["rank"]))
        if entry["lexical"] is not None:
            rrf_score += weight_map.get("lexical", 0.0) / (k + int(entry["lexical"]["rank"]))
        scored.append((rrf_score, str(chunk_id), chunk_id, entry))
    scored.sort(key=lambda item: (-item[0], item[1]))
    results: list[RankedCandidate] = []
    for rank, (rrf_score, _, _, entry) in enumerate(scored[:fused_candidate_limit], start=1):
        diagnostics = candidate_diagnostics()
        for name in ("vector", "lexical"):
            signal = entry[name]
            if signal is not None:
                diagnostics[name] = {
                    "rank": int(signal["rank"]),
                    "score": float(signal["score"]),
                }
        diagnostics["hybrid"] = {"rank": rank, "score": float(rrf_score)}
        base_passage = (
            entry["vector"]["passage"]
            if entry["vector"] is not None
            else entry["lexical"]["passage"]
        )
        results.append(finalize_candidate(base_passage, float(rrf_score), rank, diagnostics))
    return results


def _span_alternatives(passage: Any, field: str) -> list[frozenset[str]]:
    payload = getattr(passage, "lexical_spans", None)
    if isinstance(payload, dict) and field in payload:
        spans = [
            span_from_payload(entry) for entry in payload.get(field, []) if isinstance(entry, dict)
        ]
    else:
        text = (
            searchable_heading(getattr(passage, "heading", None))
            if field == "heading"
            else str(getattr(passage, "quote", ""))
        )
        if text:
            spans, _ = analyze_text(text)
        else:
            spans = []
    return [frozenset(span.expanded) for span in spans]


def _contains_span_sequence(
    candidate: list[frozenset[str]],
    query: list[frozenset[str]],
) -> bool:
    if not query or len(query) > len(candidate):
        return False
    width = len(query)
    for start in range(0, len(candidate) - width + 1):
        if all(not query[index].isdisjoint(candidate[start + index]) for index in range(width)):
            return True
    return False


def _phrase_tokens(query: str) -> list[frozenset[str]]:
    spans, _ = analyze_text(query)
    return [frozenset(span.primary) for span in spans]


def rerank_candidates(
    candidates: list[RankedCandidate],
    query: str,
    *,
    reranker: str = LOCAL_RERANKER_NAME,
) -> list[RankedCandidate]:
    if reranker == "none":
        results: list[RankedCandidate] = []
        for index, candidate in enumerate(candidates, start=1):
            diagnostics = copy_diagnostics(candidate.diagnostics)
            diagnostics["reranker"] = None
            results.append(
                finalize_candidate(
                    candidate.passage,
                    candidate.score,
                    index,
                    diagnostics,
                )
            )
        return results
    if reranker != LOCAL_RERANKER_NAME:
        raise ValueError("Unsupported reranker")
    terms, _, _ = query_terms(query)
    term_set = set(terms)
    phrase = _phrase_tokens(query)
    zero_terms = not bool(terms)
    scored: list[tuple[float, int, str, Any, dict[str, Any], float, float, float]] = []
    for pre_rank, candidate in enumerate(candidates, start=1):
        heading_spans = _span_alternatives(candidate.passage, "heading")
        body_spans = _span_alternatives(candidate.passage, "body")
        heading_tokens = set().union(*heading_spans) if heading_spans else set()
        body_tokens = set().union(*body_spans) if body_spans else set()
        all_tokens = heading_tokens | body_tokens
        matched = len(term_set & all_tokens)
        coverage = matched / len(term_set) if term_set else 0.0
        heading_matched = len(term_set & heading_tokens)
        heading_coverage = heading_matched / len(term_set) if term_set else 0.0
        phrase_hit = (
            1.0
            if not zero_terms
            and (
                _contains_span_sequence(heading_spans, phrase)
                or _contains_span_sequence(body_spans, phrase)
            )
            else 0.0
        )
        if zero_terms:
            score = 0.0
            coverage = 0.0
            heading_coverage = 0.0
            phrase_hit = 0.0
        else:
            score = (
                RERANKER_WEIGHT_COVERAGE * coverage
                + RERANKER_WEIGHT_PHRASE * phrase_hit
                + RERANKER_WEIGHT_HEADING * heading_coverage
            )
        scored.append(
            (
                score,
                pre_rank,
                str(candidate.passage.chunk_id),
                candidate,
                {
                    "name": reranker,
                    "score": float(score),
                    "term_coverage": float(coverage),
                    "phrase_hit": float(phrase_hit),
                    "heading_coverage": float(heading_coverage),
                    "zero_term_fallback": zero_terms,
                },
                coverage,
                phrase_hit,
                heading_coverage,
            )
        )
    if zero_terms:
        scored.sort(key=lambda item: (item[1], item[2]))
    else:
        scored.sort(key=lambda item: (-item[0], item[1], item[2]))
    results = []
    for final_rank, item in enumerate(scored, start=1):
        score, pre_rank, _, candidate, reranker_payload, _, _, _ = item
        diagnostics = copy_diagnostics(candidate.diagnostics)
        reranker_payload = dict(reranker_payload)
        reranker_payload["rank"] = final_rank
        diagnostics["reranker"] = reranker_payload
        results.append(
            finalize_candidate(
                candidate.passage,
                float(score),
                final_rank,
                diagnostics,
            )
        )
    return results


def fingerprint_weights() -> dict[str, float]:
    return dict(RRF_WEIGHTS)


def query_fingerprint(query: str) -> str:
    return hashlib.sha256(query.encode("utf-8")).hexdigest()


__all__ = [
    "BASE_POOL_LIMIT",
    "FUSED_CANDIDATE_LIMIT",
    "FUSION_CONFIG",
    "HYBRID_RETRIEVAL_MODE",
    "HYBRID_RRF_MODE",
    "LEXICAL_CONFIG",
    "LEXICAL_RETRIEVAL_MODE",
    "LOCAL_RERANKER_NAME",
    "RERANKER_CONFIG",
    "RERANKER_NAMES",
    "RRF_K",
    "RRF_WEIGHTS",
    "SEARCH_STRATEGIES",
    "VECTOR_RETRIEVAL_MODE",
    "RankedCandidate",
    "candidate_diagnostics",
    "copy_diagnostics",
    "empty_signal",
    "finalize_candidate",
    "rerank_candidates",
    "rrf_fuse",
]
