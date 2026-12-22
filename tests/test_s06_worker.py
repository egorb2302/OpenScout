from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import select

from scout.models import QuestionRun, RunContextPassage
from scout.rag_worker import ClaimedRun, _now, _reserve_call
from scout.search import search_corpus
from tests.s02_support import OWNER_A, create_workspace
from tests.s05_support import ask_question, indexed_source, run_run_steps
from tests.s06_support import s06_app
from tests.support import asgi_client

CONTENT = (
    "# Requirements\n\n"
    "Commercial experience with .NET and C# is required. "
    "Node.js developer experience is preferred."
)


def _no_terms(value) -> bool:
    if isinstance(value, dict):
        return all(key != "query_terms" and _no_terms(item) for key, item in value.items())
    if isinstance(value, list):
        return all(_no_terms(item) for item in value)
    return True


async def test_worker_executes_stored_hybrid_reranker_and_lexical(
    test_url: str, tmp_path, monkeypatch
) -> None:
    app = s06_app(test_url, OWNER_A, storage_dir=tmp_path / "storage")
    async with asgi_client(app) as client:
        space = await create_workspace(client, "S06 worker")
        await indexed_source(
            client, space["id"], kind="vacancy", title=".NET role", content=CONTENT
        )
        created = await ask_question(
            client,
            space["id"],
            "Where is .NET experience with Node.js developer required?",
            "s06-worker-hybrid",
            strategy="hybrid",
            reranker="local-coverage-v1",
        )
        assert created.status_code == 202, created.text
        run_id = created.json()["run_id"]
        assert await run_run_steps(app) == ["ready"]
        run = (await client.get(f"/api/v1/runs/{run_id}")).json()
        assert run["outcome"] == "answered", run
        assert run["strategy"] == "hybrid"
        assert run["reranker"] == "local-coverage-v1"
        assert run["retrieval_config"]["mode"] == "hybrid-rrf-v1"
        assert run["retrieval_config"]["fusion"]["k"] == 60
        assert run["retrieval_config"]["reranker_config"]["name"] == "local-coverage-v1"
        assert run["retrieval_config"]["counts"]["hybrid"]
        assert _no_terms(run["retrieval_config"])
        assert _no_terms(run["candidate_ids"])
        assert str(UUID(run["candidate_ids"][0]["chunk_id"]))
        assert all(
            item["diagnostics"]["reranker"]["name"] == "local-coverage-v1"
            for item in run["candidate_ids"]
        )
        assert run["citations"]
        for citation in run["citations"]:
            assert citation["quote"]
            assert citation["quote"] in CONTENT
        async with app.state.sessionmaker() as session:
            row = (
                await session.execute(select(QuestionRun).where(QuestionRun.id == UUID(run_id)))
            ).scalar_one()
            assert row.retrieval_strategy == "hybrid"
            assert row.reranker == "local-coverage-v1"
            assert "'query_terms':" not in str(row.retrieval_config)
            assert "'query_terms':" not in str(row.candidate_ids)

        def _forbidden(*args, **kwargs):
            raise AssertionError("lexical strategy must not embed the query")

        monkeypatch.setattr("scout.search.embedding_model_for", _forbidden)
        lexical = await ask_question(
            client,
            space["id"],
            "Where is .NET required?",
            "s06-worker-lexical",
            strategy="lexical",
        )
        assert lexical.status_code == 202, lexical.text
        lexical_id = lexical.json()["run_id"]
        assert await run_run_steps(app) == ["ready"]
        lexical_run = (await client.get(f"/api/v1/runs/{lexical_id}")).json()
        assert lexical_run["outcome"] == "answered", lexical_run
        assert lexical_run["strategy"] == "lexical"
        assert lexical_run["retrieval_config"]["mode"] == "lexical-fts-v1"
        assert lexical_run["retrieval_config"]["counts"]["vector"] is None
        assert lexical_run["retrieval_config"]["counts"]["lexical"]["pool_count"] >= 1
        assert lexical_run["citations"]
        assert _no_terms(lexical_run["retrieval_config"])
        assert _no_terms(lexical_run["candidate_ids"])
    await app.state.engine.dispose()


async def test_worker_legacy_vector_policy_row_and_empty_retrieval_config(
    test_url: str, tmp_path
) -> None:
    app = s06_app(test_url, OWNER_A, storage_dir=tmp_path / "storage")
    async with asgi_client(app) as client:
        space = await create_workspace(client, "S06 legacy vector")
        await indexed_source(
            client, space["id"], kind="vacancy", title=".NET role", content=CONTENT
        )
        created = await ask_question(
            client,
            space["id"],
            "Where is .NET experience required?",
            "s06-legacy-vector",
            strategy="vector",
            reranker="none",
        )
        assert created.status_code == 202, created.text
        run_id = UUID(created.json()["run_id"])
        async with app.state.sessionmaker() as session, session.begin():
            row = (
                await session.execute(
                    select(QuestionRun).where(QuestionRun.id == run_id).with_for_update()
                )
            ).scalar_one()
            row.retrieval_config = {}
        assert await run_run_steps(app) == ["ready"]
        run = (await client.get(f"/api/v1/runs/{run_id}")).json()
        assert run["strategy"] == "vector"
        assert run["reranker"] == "none"
        assert run["retrieval_config"]["mode"] == "vector-exact-v1"
        assert run["retrieval_config"]["fusion"] is None
        assert run["retrieval_config"]["counts"]["vector"]["pool_count"] >= 1
        assert run["outcome"] == "answered", run
    await app.state.engine.dispose()


async def test_worker_auth_drop_preserves_hybrid_reranker_policy_and_counts(
    test_url: str, tmp_path
) -> None:
    app = s06_app(test_url, OWNER_A, storage_dir=tmp_path / "storage")
    async with asgi_client(app) as client:
        space = await create_workspace(client, "S06 auth drop")
        source = await indexed_source(
            client, space["id"], kind="vacancy", title=".NET role", content=CONTENT
        )
        question = "Where is .NET experience with Node.js developer required?"
        created = await ask_question(
            client,
            space["id"],
            question,
            "s06-auth-drop",
            strategy="hybrid",
            reranker="local-coverage-v1",
            source_ids=[source["id"]],
        )
        assert created.status_code == 202, created.text
        run_id = UUID(created.json()["run_id"])
        async with app.state.sessionmaker() as session:
            result = await search_corpus(
                session,
                app.state.settings,
                UUID(space["id"]),
                OWNER_A,
                question,
                (UUID(source["id"]),),
                None,
                limit=20,
                pool_limit=20,
                requested_limit=20,
                strategy="hybrid",
                reranker="local-coverage-v1",
            )
        passages = result.candidates
        assert 1 <= len(passages) <= 10
        coverage = dict(result.coverage)
        coverage["skipped"] = dict(coverage["skipped"])
        coverage["skipped"].setdefault("oversized_passage", 0)
        coverage["skipped"].setdefault("authorization_dropped", 0)
        coverage["skipped"].setdefault("context_budget", 0)
        candidate_ids = [
            {
                "chunk_id": str(p.chunk_id),
                "version_id": str(p.version_id),
                "source_id": str(p.source_id),
                "rank": p.rank,
                "score": p.score,
                "selected": True,
                "diagnostics": p.diagnostics,
            }
            for p in passages
        ]
        async with app.state.sessionmaker() as session, session.begin():
            now = await _now(session)
            run = (
                await session.execute(
                    select(QuestionRun).where(QuestionRun.id == run_id).with_for_update()
                )
            ).scalar_one()
            run.status = "answering"
            run.attempt = 1
            run.claim_epoch = 1
            run.lease_until = now + timedelta(seconds=30)
            run.lease_renewed_at = now
            run.deadline_at = now + timedelta(seconds=60)
            run.retrieval_config = result.retrieval_config
            run.corpus_revision = result.corpus_revision
            run.coverage = coverage
            run.candidate_ids = candidate_ids
            for position, passage in enumerate(passages):
                session.add(
                    RunContextPassage(
                        run_id=run_id,
                        chunk_id=passage.chunk_id,
                        source_id=passage.source_id,
                        source_version_id=passage.version_id,
                        generation_id=passage.generation_id,
                        selected_position=position,
                        state="proposed",
                        created_at=now,
                    )
                )
        deleted = await client.delete(f"/api/v1/spaces/{space['id']}/sources/{source['id']}")
        assert deleted.status_code == 200, deleted.text
        claimed = ClaimedRun(
            run_id=run_id,
            workspace_id=UUID(space["id"]),
            owner_id=OWNER_A,
            question=question,
            top_k=5,
            provider="reference",
            model_id="demo-extractive-v1",
            live_config_hash=None,
            filters={"source_ids": [source["id"]], "kinds": None},
            attempt=1,
            max_attempts=3,
            claim_epoch=1,
            deadline_at=datetime.now(UTC) + timedelta(seconds=60),
            retrieval_strategy="hybrid",
            reranker="local-coverage-v1",
        )
        reservation = await _reserve_call(
            app.state.sessionmaker,
            app.state.settings,
            claimed,
            1,
            passages,
            coverage,
            result.retrieval_config,
            candidate_ids,
            (),
            [],
        )
        assert reservation["status"] == "ready"
        after = (await client.get(f"/api/v1/runs/{run_id}")).json()
        assert after["status"] == "ready"
        assert after["outcome"] == "insufficient_evidence"
        assert after["coverage"]["skipped"]["authorization_dropped"] == len(passages)
        config = after["retrieval_config"]
        assert after["strategy"] == "hybrid"
        assert after["reranker"] == "local-coverage-v1"
        assert config["mode"] == "hybrid-rrf-v1"
        assert config["strategy"] == "hybrid"
        assert config["reranker"] == "local-coverage-v1"
        assert config["fusion"]["k"] == 60
        assert config["lexical_config"]["normalization"] == "scout-lexical-v1"
        assert config["reranker_config"]["name"] == "local-coverage-v1"
        assert config["base_pool_limit"] == 20
        assert config["fused_candidate_limit"] == 10
        assert config["counts"]["hybrid"]["pool_count"] >= 1
        assert config["counts"]["vector"]["pool_count"] >= 1
        assert config["selected_passages"] == 0
        assert _no_terms(config)
        assert after["candidate_ids"]
        assert all("diagnostics" in item for item in after["candidate_ids"])
        assert _no_terms(after["candidate_ids"])
    await app.state.engine.dispose()


__all__ = ["_no_terms", "test_worker_executes_stored_hybrid_reranker_and_lexical"]
