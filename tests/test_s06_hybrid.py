from types import SimpleNamespace

import pytest

from scout.hybrid import (
    FUSED_CANDIDATE_LIMIT,
    LOCAL_RERANKER_NAME,
    RRF_K,
    candidate_diagnostics,
    finalize_candidate,
    rerank_candidates,
    rrf_fuse,
)
from scout.lexical import quick_document_text
from tests.s02_support import OWNER_A, create_workspace
from tests.s06_support import compare, indexed_source, s06_app, search
from tests.support import asgi_client


def _passage(chunk_id: str, rank: int, score: float):
    return SimpleNamespace(chunk_id=chunk_id, rank=rank, score=score)


def test_rrf_manual_formula_ties_and_cap() -> None:
    a, b, c, d = "a", "b", "c", "d"
    fused = rrf_fuse(
        [_passage(a, 1, 0.9), _passage(b, 2, 0.8), _passage(c, 3, 0.7)],
        [_passage(b, 1, 0.6), _passage(a, 2, 0.5), _passage(d, 3, 0.4)],
    )
    by_id = {item.passage.chunk_id: item for item in fused}
    assert by_id[a].score == pytest.approx(1 / (RRF_K + 1) + 1 / (RRF_K + 2))
    assert by_id[b].score == pytest.approx(1 / (RRF_K + 2) + 1 / (RRF_K + 1))
    assert by_id[c].score == pytest.approx(1 / (RRF_K + 3))
    assert by_id[d].score == pytest.approx(1 / (RRF_K + 3))
    assert [item.passage.chunk_id for item in fused] == [a, b, c, d]
    assert by_id[a].diagnostics["vector"] == {"rank": 1, "score": 0.9}
    assert by_id[a].diagnostics["lexical"] == {"rank": 2, "score": 0.5}
    assert by_id[a].diagnostics["hybrid"]["rank"] == 1
    assert by_id[a].diagnostics["reranker"] is None
    assert by_id[a].diagnostics["final"]["rank"] == 1
    reversed_fused = rrf_fuse(
        [_passage(c, 3, 0.7), _passage(b, 2, 0.8), _passage(a, 1, 0.9)],
        [_passage(d, 3, 0.4), _passage(a, 2, 0.5), _passage(b, 1, 0.6)],
    )
    assert [item.passage.chunk_id for item in reversed_fused] == [a, b, c, d]


def test_rrf_tie_at_boundary_uses_chunk_id() -> None:
    common = [f"c{i}" for i in range(1, 10)]
    vector = [_passage(chunk, index, 1.0) for index, chunk in enumerate(common, start=1)] + [
        _passage("b", 10, 0.1)
    ]
    lexical = [_passage(chunk, index, 1.0) for index, chunk in enumerate(common, start=1)] + [
        _passage("a", 10, 0.1)
    ]
    fused = rrf_fuse(vector, lexical)
    assert len(fused) == FUSED_CANDIDATE_LIMIT
    assert [item.passage.chunk_id for item in fused] == common + ["a"]
    reordered = rrf_fuse(list(reversed(vector)), list(reversed(lexical)))
    assert {item.passage.chunk_id for item in reordered} == set(common + ["a"])
    assert [item.score for item in reordered] == sorted(
        [item.score for item in reordered], reverse=True
    )


def _candidate(chunk_id: str, heading: str | None, quote: str):
    text, payload = quick_document_text(heading, quote)
    passage = SimpleNamespace(
        chunk_id=chunk_id,
        heading=heading,
        quote=quote,
        lexical_spans=payload,
    )
    diagnostics = candidate_diagnostics()
    diagnostics["hybrid"] = {"rank": 1, "score": 0.05}
    return finalize_candidate(passage, 0.05, 1, diagnostics)


def test_reranker_formula_phrase_span_boundary_and_zero_terms() -> None:
    developer = _candidate("dev", None, "Node.js developer role")
    other = _candidate("other", None, "Python backend role")
    candidates = [
        finalize_candidate(developer.passage, 0.05, 1, developer.diagnostics),
        finalize_candidate(other.passage, 0.04, 2, other.diagnostics),
    ]
    ranked = rerank_candidates(candidates, "Node.js developer", reranker=LOCAL_RERANKER_NAME)
    assert ranked[0].passage.chunk_id == "dev"
    rerank_diag = ranked[0].diagnostics["reranker"]
    assert rerank_diag["term_coverage"] == 1.0
    assert rerank_diag["phrase_hit"] == 1.0
    assert rerank_diag["score"] == pytest.approx(0.60 + 0.25)
    assert ranked[0].diagnostics["final"] == {"rank": 1, "score": ranked[0].score}
    split = _candidate("split", None, "Node.js")
    ranked_split = rerank_candidates(
        [finalize_candidate(split.passage, 0.05, 1, split.diagnostics)],
        "Node.js developer",
        reranker=LOCAL_RERANKER_NAME,
    )
    assert ranked_split[0].diagnostics["reranker"]["phrase_hit"] == 0.0
    assert ranked_split[0].diagnostics["reranker"]["term_coverage"] == pytest.approx(0.5)
    zero = _candidate("zero", None, "the")
    zero_entry = finalize_candidate(zero.passage, 0.03, 1, zero.diagnostics)
    fallback = rerank_candidates([zero_entry], "the and ???", reranker=LOCAL_RERANKER_NAME)
    assert fallback[0].diagnostics["reranker"]["score"] == 0.0
    assert fallback[0].diagnostics["reranker"]["phrase_hit"] == 0.0
    assert fallback[0].diagnostics["reranker"]["zero_term_fallback"] is True
    assert fallback[0].rank == 1
    assert fallback[0].score == 0.0
    internet = _candidate("internet", None, "internet services")
    net_ranked = rerank_candidates(
        [finalize_candidate(internet.passage, 0.05, 1, internet.diagnostics)],
        "net",
        reranker=LOCAL_RERANKER_NAME,
    )
    assert net_ranked[0].diagnostics["reranker"]["term_coverage"] == 0.0
    assert net_ranked[0].diagnostics["reranker"]["phrase_hit"] == 0.0
    csharp = _candidate("cpp", None, "C++ and C developer")
    csharp_ranked = rerank_candidates(
        [finalize_candidate(csharp.passage, 0.05, 1, csharp.diagnostics)],
        "C#",
        reranker=LOCAL_RERANKER_NAME,
    )
    assert csharp_ranked[0].diagnostics["reranker"]["term_coverage"] == 0.0
    plain_class = _candidate("plain", None, "class only")
    class_ranked = rerank_candidates(
        [finalize_candidate(plain_class.passage, 0.05, 1, plain_class.diagnostics)],
        "class_",
        reranker=LOCAL_RERANKER_NAME,
    )
    assert class_ranked[0].diagnostics["reranker"]["term_coverage"] == 0.0
    trailing_class = _candidate("trailing", None, "class_ only")
    trailing_ranked = rerank_candidates(
        [finalize_candidate(trailing_class.passage, 0.05, 1, trailing_class.diagnostics)],
        "class_",
        reranker=LOCAL_RERANKER_NAME,
    )
    assert trailing_ranked[0].diagnostics["reranker"]["term_coverage"] == 1.0
    assert trailing_ranked[0].diagnostics["reranker"]["phrase_hit"] == 1.0


async def test_hybrid_compare_caps_and_paraphrase_with_distractors(test_url: str, tmp_path) -> None:
    app = s06_app(test_url, OWNER_A, storage_dir=tmp_path / "storage")
    async with asgi_client(app) as client:
        space = await create_workspace(client, "S06 hybrid")
        target = await indexed_source(
            client,
            space["id"],
            kind="vacancy",
            title="Retrieval team",
            content=(
                "We documented retrieval workflows for archived records. "
                "This role builds reliable evidence pipelines."
            ),
        )
        dotnet = await indexed_source(
            client,
            space["id"],
            kind="vacancy",
            title=".NET developer",
            content="Commercial experience with .NET, C#, and ASP.NET required.",
        )
        existing = await indexed_source(
            client,
            space["id"],
            kind="note",
            title="Existing note",
            content="A note about general engineering practices.",
        )
        for index in range(24):
            await indexed_source(
                client,
                space["id"],
                kind="note",
                title=f"Distractor {index}",
                content=f"Unrelated archival note number {index} about gardening and cooking.",
            )
        paraphrase = await search(
            client,
            space["id"],
            "documenting retrieve workflow",
            strategy="vector",
            limit=5,
        )
        target_rank = next(
            (
                item["rank"]
                for item in paraphrase["candidates"]
                if item["source_id"] == target["id"]
            ),
            None,
        )
        assert target_rank is not None and target_rank <= 5, paraphrase
        assert paraphrase["retrieval_config"]["mode"] == "vector-exact-v1"
        lexical = await search(
            client,
            space["id"],
            "documenting retrieve workflow",
            strategy="lexical",
            limit=10,
        )
        assert all(item["source_id"] != target["id"] for item in lexical["candidates"])
        assert lexical["retrieval_config"]["mode"] == "lexical-fts-v1"
        hybrid = await search(
            client,
            space["id"],
            "documenting retrieve workflow",
            strategy="hybrid",
            limit=20,
        )
        assert len(hybrid["candidates"]) <= 10
        assert hybrid["retrieval_config"]["mode"] == "hybrid-rrf-v1"
        assert hybrid["strategy"] == "hybrid"
        assert hybrid["reranker"] == "none"
        by_id = {item["chunk_id"]: item for item in hybrid["candidates"]}
        assert by_id
        for item in hybrid["candidates"]:
            diag = item["diagnostics"]
            assert diag["hybrid"] is not None
            expected = 0.0
            if diag["vector"] is not None and diag["vector"]["rank"] is not None:
                expected += 1 / (60 + diag["vector"]["rank"])
            if diag["lexical"] is not None and diag["lexical"]["rank"] is not None:
                expected += 1 / (60 + diag["lexical"]["rank"])
            assert diag["hybrid"]["score"] == pytest.approx(expected)
        comparison = await compare(
            client,
            space["id"],
            "documenting retrieve workflow",
            limit=5,
        )
        assert comparison["limit"] == 5
        assert set(comparison["strategies"]) == {"vector", "lexical", "hybrid"}
        vector_ids = {
            item["source_id"] for item in comparison["strategies"]["vector"]["candidates"]
        }
        lexical_ids = {
            item["source_id"] for item in comparison["strategies"]["lexical"]["candidates"]
        }
        hybrid_ids = {
            item["source_id"] for item in comparison["strategies"]["hybrid"]["candidates"]
        }
        assert target["id"] in vector_ids
        assert target["id"] not in lexical_ids
        assert hybrid_ids
        for name, strategy_body in comparison["strategies"].items():
            assert strategy_body["candidate_count"] == len(strategy_body["candidates"])
            assert strategy_body["returned_count"] == len(strategy_body["candidates"])
            assert strategy_body["pool_count"] >= strategy_body["candidate_count"]
            assert strategy_body["retrieval_config"]["strategy"] == name
        assert comparison["corpus_revision"]
        compare_hybrid_signal = comparison["strategies"]["vector"]["candidates"][0]["diagnostics"][
            "hybrid"
        ]
        assert compare_hybrid_signal is None or compare_hybrid_signal["rank"] is not None
        reranked = await search(
            client,
            space["id"],
            ".NET developer",
            strategy="hybrid",
            reranker="local-coverage-v1",
            limit=10,
        )
        assert reranked["reranker"] == "local-coverage-v1"
        assert reranked["diagnostics"]["reranking"]["name"] == "local-coverage-v1"
        assert reranked["candidates"]
        assert reranked["candidates"][0]["diagnostics"]["reranker"] is not None
        dotnet_lexical = await search(
            client,
            space["id"],
            ".NET",
            strategy="lexical",
            limit=10,
        )
        ids = {item["source_id"] for item in dotnet_lexical["candidates"]}
        assert dotnet["id"] in ids
        assert existing["id"] not in ids
    await app.state.engine.dispose()
