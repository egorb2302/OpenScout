import asyncio
import json
import logging
import time
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import select, text

from scout.models import (
    QuestionRun,
    QuestionRunCall,
    RunCitation,
    RunClaim,
    RunContextPassage,
)
from scout.rag_worker import (
    _cancel_or_leave_reservation,
    _now,
    _reserve_call,
    claim_next_question_run,
    expire_due_question_runs,
    process_claimed_question_run,
)
from scout.search import search_corpus
from scout.worker import process_next_question_run, run_worker_once
from tests.s02_support import OWNER_A, create_workspace
from tests.s03_support import upload_source_file
from tests.s05_support import (
    FakeAnswerModel,
    ask_question,
    fake_factory,
    indexed_source,
    live_settings,
    provider_result,
    run_run_steps,
    s05_app,
)
from tests.support import asgi_client

CONTENT_A = (
    "# Requirements\n\n"
    "Commercial experience evaluating RAG pipelines is required. "
    "Python engineering experience is required."
)
CONTENT_B = (
    "# Alternative\n\n"
    "Commercial RAG evaluation experience is preferred. "
    "Python backend engineering is preferred."
)
UNRELATED = "# Misc\n\nCooking recipes with tomatoes and basil for dinner."


async def _candidate(client, space_id: str, query: str = "commercial RAG pipelines evaluation"):
    response = await client.post(
        f"/api/v1/spaces/{space_id}/search",
        json={"query": query, "limit": 5},
    )
    assert response.status_code == 200, response.text
    items = response.json()["candidates"]
    assert items
    return items


def _draft_for(candidate: dict, text: str | None = None, quote: str | None = None) -> dict:
    quote_text = quote or "Commercial experience evaluating RAG pipelines is required."
    return {
        "outcome": "answered",
        "claims": [
            {
                "text": text or "Commercial RAG evaluation is required.",
                "status": "cited",
                "citations": [{"chunk_id": candidate["chunk_id"], "quote": quote_text}],
            }
        ],
        "missing_evidence": [],
    }


async def test_worker_once_processes_job_generation_and_question_run_fairly(
    test_url: str, tmp_path, caplog
) -> None:
    storage = tmp_path / "storage"
    app = s05_app(test_url, OWNER_A, storage_dir=storage)
    secret_question = "Where is commercial RAG pipeline evaluation required?"
    source_quote = "Commercial experience evaluating RAG pipelines is required."
    async with asgi_client(app) as client:
        space = await create_workspace(client, "S05 fair worker")
        await indexed_source(
            client, space["id"], kind="vacancy", title="Existing", content=CONTENT_A
        )
        upload = await upload_source_file(
            client,
            space["id"],
            filename="queued.txt",
            data=b"Queued upload about Python backend systems.",
            title="Queued upload",
            idempotency_key="fair-upload",
        )
        assert upload.status_code == 202
        upload_job_id = upload.json()["job_id"]
        created = await ask_question(client, space["id"], secret_question, "fair-run")
        assert created.status_code == 202
        run_id = created.json()["run_id"]
        with caplog.at_level(logging.INFO, logger="scout"):
            worked = await run_worker_once(app.state.settings)
            assert worked is True
        job_after = await client.get(f"/api/v1/jobs/{upload_job_id}")
        assert job_after.json()["stage"] == "ready"
        run_after = await client.get(f"/api/v1/runs/{run_id}")
        assert run_after.json()["status"] == "ready"
        events = [
            json.loads(record.getMessage())
            for record in caplog.records
            if record.name.startswith("scout") and record.getMessage().startswith("{")
        ]
        processed = [item for item in events if item.get("event") == "question_run_processed"]
        assert processed and processed[0]["run_id"] == run_id
        assert processed[0]["claim_count"] >= 1
        assert processed[0]["citation_count"] >= 1
        log_text = "\n".join(record.getMessage() for record in caplog.records)
        assert secret_question not in log_text
        assert source_quote not in log_text
        assert "local-stub-key" not in log_text
    await app.state.engine.dispose()


async def test_crash_after_reservation_reclaims_ambiguous_without_duplicate_call(
    test_url: str, tmp_path
) -> None:
    with _StubLive() as stub:
        reply = {"status": 200, "body": _chat("{}")}
        stub.set_behaviors([reply])
        kwargs = live_settings(
            test_url,
            stub.base_url,
            job_lease_seconds=1,
            question_run_timeout_seconds=20,
            live_model_max_output_tokens=100,
        )
        app = s05_app(test_url, OWNER_A, storage_dir=tmp_path / "storage", **kwargs)
        async with asgi_client(app) as client:
            space = await create_workspace(client, "S05 crash")
            await indexed_source(client, space["id"], kind="vacancy", title="A", content=CONTENT_A)
            candidate = (await _candidate(client, space["id"]))[0]
            stub.set_behaviors([{"status": 200, "body": _chat(json.dumps(_draft_for(candidate)))}])
            created = await ask_question(
                client, space["id"], "Where is commercial RAG evaluation required?", "crash-run"
            )
            assert created.status_code == 202
            run_id = UUID(created.json()["run_id"])
            cancelling = FakeAnswerModel([asyncio.CancelledError()])
            claimed = await claim_next_question_run(app.state.sessionmaker, app.state.settings)
            assert claimed is not None and claimed.run_id == run_id
            with pytest.raises(asyncio.CancelledError):
                await process_claimed_question_run(
                    app.state.sessionmaker,
                    app.state.settings,
                    claimed,
                    answer_model_factory=fake_factory(cancelling),
                )
            async with app.state.sessionmaker() as session, session.begin():
                await session.execute(
                    text(
                        "UPDATE question_runs SET lease_until = clock_timestamp() "
                        "- interval '1 second' WHERE id = :id"
                    ),
                    {"id": run_id},
                )
            # Reaper and claim race on the expired last-attempt reserved run.
            async with app.state.sessionmaker() as session:
                calls = list(
                    (
                        await session.execute(
                            select(QuestionRunCall).where(QuestionRunCall.run_id == run_id)
                        )
                    )
                    .scalars()
                    .all()
                )
            assert len(calls) == 1 and calls[0].status == "reserved"
            expired = await expire_due_question_runs(app.state.sessionmaker, app.state.settings)
            assert expired == 1
            assert (
                await process_next_question_run(app.state.sessionmaker, app.state.settings) is None
            )
            run = (await client.get(f"/api/v1/runs/{run_id}")).json()
            assert run["status"] == "failed"
            assert run["error_code"] == "model_call_ambiguous"
            assert run["retryable"] is False
            assert run["evidence_lost"] is False
            assert run["claims"] == [] and run["citations"] == []
            assert run["calls"][0]["status"] == "ambiguous"
            assert run["calls"][0]["outcome"] == "model_call_ambiguous"
            assert run["model_call_count"] == 1
            assert run["retrieval_config"]["selected_chunk_ids"]
            assert run["corpus_revision"]
            assert len(cancelling.requests) == 1
            assert len(stub.records) == 0
    await app.state.engine.dispose()


async def test_cancelled_reservation_and_expired_fence_leave_decision_to_expiry(
    test_url: str, tmp_path
) -> None:
    with _StubLive() as stub:
        kwargs = live_settings(test_url, stub.base_url, job_lease_seconds=30)
        app = s05_app(test_url, OWNER_A, storage_dir=tmp_path / "storage", **kwargs)
        async with asgi_client(app) as client:
            space = await create_workspace(client, "S05 cancel")
            await indexed_source(client, space["id"], kind="vacancy", title="A", content=CONTENT_A)
            created = await ask_question(
                client, space["id"], "Where is commercial RAG evaluation required?", "cancel-run"
            )
            assert created.status_code == 202
            run_id = UUID(created.json()["run_id"])
            now = await _seed_reserved_answering_run(app, run_id, claim_epoch=1)
            from scout.rag_worker import ClaimedRun

            claimed = ClaimedRun(
                run_id=run_id,
                workspace_id=UUID(space["id"]),
                owner_id=OWNER_A,
                question="q",
                top_k=5,
                provider="live",
                model_id="stub-model-1",
                live_config_hash="a" * 64,
                filters={},
                attempt=1,
                max_attempts=3,
                claim_epoch=1,
                deadline_at=now,
            )
            await _cancel_or_leave_reservation(
                app.state.sessionmaker, app.state.settings, claimed, 1, "run_timeout"
            )
            cancelled = (await client.get(f"/api/v1/runs/{run_id}")).json()
            assert cancelled["status"] == "failed"
            assert cancelled["error_code"] == "run_timeout"
            assert cancelled["calls"][0]["status"] == "cancelled"
            assert cancelled["calls"][0]["outcome"] == "not_dispatched"
            assert cancelled["calls"][0]["cost_estimate"] is None
            assert cancelled["usage"]["outcome"] == "not_dispatched"
            assert cancelled["usage"]["cost_estimate"] is None
            assert cancelled["usage"]["input_tokens"] is None
            assert cancelled["usage"]["output_tokens"] is None
            assert cancelled["usage"]["latency_ms"] == 0.0
            assert await expire_due_question_runs(app.state.sessionmaker, app.state.settings) == 0
            still = (await client.get(f"/api/v1/runs/{run_id}")).json()
            assert still["error_code"] == "run_timeout"
            assert still["calls"][0]["status"] == "cancelled"

            created2 = await ask_question(
                client, space["id"], "Where is commercial RAG evaluation required?", "cancel-stale"
            )
            assert created2.status_code == 202
            run_id2 = UUID(created2.json()["run_id"])
            now2 = await _seed_reserved_answering_run(
                app, run_id2, claim_epoch=1, expired_lease=True
            )
            claimed2 = ClaimedRun(
                run_id=run_id2,
                workspace_id=UUID(space["id"]),
                owner_id=OWNER_A,
                question="q",
                top_k=5,
                provider="live",
                model_id="stub-model-1",
                live_config_hash="a" * 64,
                filters={},
                attempt=1,
                max_attempts=3,
                claim_epoch=1,
                deadline_at=now2,
            )
            await _cancel_or_leave_reservation(
                app.state.sessionmaker, app.state.settings, claimed2, 1, "run_timeout"
            )
            async with app.state.sessionmaker() as session:
                call = (
                    await session.execute(
                        select(QuestionRunCall).where(QuestionRunCall.run_id == run_id2)
                    )
                ).scalar_one()
                assert call.status == "reserved"
            assert await expire_due_question_runs(app.state.sessionmaker, app.state.settings) == 1
            expired = (await client.get(f"/api/v1/runs/{run_id2}")).json()
            assert expired["status"] == "failed"
            assert expired["error_code"] == "model_call_ambiguous"
            assert expired["calls"][0]["status"] == "ambiguous"
    await app.state.engine.dispose()


async def test_cancelled_repair_reservation_keeps_dispatched_usage(test_url: str, tmp_path) -> None:
    with _StubLive() as stub:
        kwargs = live_settings(
            test_url,
            stub.base_url,
            job_lease_seconds=30,
            live_model_input_cost_per_mtok=1.0,
            live_model_output_cost_per_mtok=2.0,
        )
        app = s05_app(test_url, OWNER_A, storage_dir=tmp_path / "storage", **kwargs)
        async with asgi_client(app) as client:
            space = await create_workspace(client, "S05 cancel repair")
            await indexed_source(client, space["id"], kind="vacancy", title="A", content=CONTENT_A)
            created = await ask_question(
                client, space["id"], "Where is commercial RAG evaluation required?", "cancel-repair"
            )
            assert created.status_code == 202
            run_id = UUID(created.json()["run_id"])
            deadline_at = await _seed_repair_reserved_answering_run(app, run_id)
            from scout.rag_worker import ClaimedRun

            claimed = ClaimedRun(
                run_id=run_id,
                workspace_id=UUID(space["id"]),
                owner_id=OWNER_A,
                question="q",
                top_k=5,
                provider="live",
                model_id="stub-model-1",
                live_config_hash="a" * 64,
                filters={},
                attempt=1,
                max_attempts=3,
                claim_epoch=1,
                deadline_at=deadline_at,
            )
            await _cancel_or_leave_reservation(
                app.state.sessionmaker, app.state.settings, claimed, 2, "run_timeout"
            )
            cancelled = (await client.get(f"/api/v1/runs/{run_id}")).json()
            assert cancelled["status"] == "failed"
            assert cancelled["error_code"] == "run_timeout"
            assert cancelled["model_call_count"] == 2
            assert cancelled["validation_attempts"] == 1
            assert cancelled["calls"][0]["status"] == "completed"
            assert cancelled["calls"][0]["outcome"] == "invalid_output"
            assert cancelled["calls"][1]["kind"] == "repair"
            assert cancelled["calls"][1]["status"] == "cancelled"
            assert cancelled["calls"][1]["outcome"] == "not_dispatched"
            assert cancelled["calls"][1]["cost_estimate"] is None
            assert cancelled["usage"]["outcome"] == "run_timeout"
            assert cancelled["usage"]["input_tokens"] == 15
            assert cancelled["usage"]["output_tokens"] == 7
            assert cancelled["usage"]["cost_estimate"] == pytest.approx(
                (15 * 1.0 + 7 * 2.0) / 1_000_000.0
            )
            assert cancelled["usage"]["latency_ms"] == 250.0
            listed = (await client.get(f"/api/v1/spaces/{space['id']}/runs")).json()
            assert listed["items"][0]["usage"] == cancelled["usage"]
    await app.state.engine.dispose()


async def _seed_reserved_answering_run(
    app, run_id: UUID, *, claim_epoch: int, expired_lease: bool = False
):
    async with app.state.sessionmaker() as session, session.begin():
        now = await _now(session)
        lease_expr = (
            "clock_timestamp() - interval '1 second'"
            if expired_lease
            else "clock_timestamp() + interval '30 seconds'"
        )
        await session.execute(
            text(
                f"UPDATE question_runs SET status='answering', attempt=1, claim_epoch=:epoch, "
                f"lease_until={lease_expr}, lease_renewed_at=clock_timestamp(), "
                f"deadline_at=clock_timestamp() + interval '60 seconds', "
                f"error_code=NULL, completed_at=NULL, outcome=NULL, evidence_lost=false, "
                f"updated_at=clock_timestamp() WHERE id=:id"
            ),
            {"id": run_id, "epoch": claim_epoch},
        )
        session.add(
            QuestionRunCall(
                id=__import__("uuid").uuid4(),
                run_id=run_id,
                call_index=1,
                kind="initial",
                claim_epoch=claim_epoch,
                status="reserved",
                outcome=None,
                error_code=None,
                validation_errors=[],
                input_tokens=None,
                output_tokens=None,
                cost_estimate=None,
                reserved_cost_usd=0.0,
                latency_ms=None,
                started_at=now,
                completed_at=None,
            )
        )
    return datetime.now(UTC) + __import__("datetime").timedelta(seconds=60)


async def _seed_repair_reserved_answering_run(app, run_id: UUID) -> datetime:
    async with app.state.sessionmaker() as session, session.begin():
        now = await _now(session)
        await session.execute(
            text(
                "UPDATE question_runs SET status='answering', attempt=1, claim_epoch=1, "
                "lease_until=clock_timestamp() + interval '30 seconds', "
                "lease_renewed_at=clock_timestamp(), "
                "deadline_at=clock_timestamp() + interval '60 seconds', "
                "error_code=NULL, completed_at=NULL, outcome=NULL, evidence_lost=false, "
                "model_call_count=2, validation_attempts=1, usage=NULL, "
                "updated_at=clock_timestamp() WHERE id=:id"
            ),
            {"id": run_id},
        )
        session.add(
            QuestionRunCall(
                id=__import__("uuid").uuid4(),
                run_id=run_id,
                call_index=1,
                kind="initial",
                claim_epoch=1,
                status="completed",
                outcome="invalid_output",
                error_code=None,
                validation_errors=["invalid_schema"],
                input_tokens=15,
                output_tokens=7,
                cost_estimate=(15 * 1.0 + 7 * 2.0) / 1_000_000.0,
                reserved_cost_usd=0.01,
                latency_ms=250.0,
                started_at=now,
                completed_at=now,
            )
        )
        session.add(
            QuestionRunCall(
                id=__import__("uuid").uuid4(),
                run_id=run_id,
                call_index=2,
                kind="repair",
                claim_epoch=1,
                status="reserved",
                outcome=None,
                error_code=None,
                validation_errors=[],
                input_tokens=None,
                output_tokens=None,
                cost_estimate=None,
                reserved_cost_usd=0.01,
                latency_ms=None,
                started_at=now,
                completed_at=None,
            )
        )
    return datetime.now(UTC) + __import__("datetime").timedelta(seconds=60)


async def test_initial_dispatch_drops_deleted_proposed_passages_and_abstains(
    test_url: str, tmp_path
) -> None:
    app = s05_app(test_url, OWNER_A, storage_dir=tmp_path / "storage")
    async with asgi_client(app) as client:
        space = await create_workspace(client, "S05 predispatch drop")
        source = await indexed_source(
            client, space["id"], kind="vacancy", title="A", content=CONTENT_A
        )
        question = "Where is commercial RAG evaluation required?"
        created = await ask_question(
            client, space["id"], question, "predispatch", source_ids=[source["id"]]
        )
        assert created.status_code == 202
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
                limit=5,
                pool_limit=20,
                requested_limit=20,
            )
        passages = result.candidates
        assert passages
        coverage = dict(result.coverage)
        coverage["skipped"] = dict(coverage["skipped"])
        coverage["skipped"].setdefault("oversized_passage", 0)
        coverage["skipped"].setdefault("authorization_dropped", 0)
        coverage["skipped"].setdefault("context_budget", 0)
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
            run.lease_until = now + __import__("datetime").timedelta(seconds=30)
            run.lease_renewed_at = now
            run.deadline_at = now + __import__("datetime").timedelta(seconds=60)
            run.retrieval_config = result.retrieval_config
            run.corpus_revision = result.corpus_revision
            run.coverage = coverage
            run.candidate_ids = [
                {
                    "chunk_id": str(p.chunk_id),
                    "version_id": str(p.version_id),
                    "source_id": str(p.source_id),
                    "rank": p.rank,
                    "score": p.score,
                    "selected": True,
                }
                for p in passages
            ]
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
        assert deleted.status_code == 200
        from scout.rag_worker import ClaimedRun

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
            deadline_at=datetime.now(UTC) + __import__("datetime").timedelta(seconds=60),
        )
        reservation = await _reserve_call(
            app.state.sessionmaker,
            app.state.settings,
            claimed,
            1,
            passages,
            coverage,
            result.retrieval_config,
            run.candidate_ids,
            (),
            [],
        )
        assert reservation["status"] == "ready"
        after = (await client.get(f"/api/v1/runs/{run_id}")).json()
        assert after["status"] == "ready"
        assert after["outcome"] == "insufficient_evidence"
        assert after["evidence_lost"] is False
        assert after["claims"] == [] and after["citations"] == []
        assert after["model_call_count"] == 0
        assert after["coverage"]["skipped"]["authorization_dropped"] == len(passages)
        assert after["retrieval_config"]["selected_passages"] == 0
        assert after["calls"] == []
    await app.state.engine.dispose()


async def test_queued_run_source_deleted_before_processing_abstains(
    test_url: str, tmp_path
) -> None:
    app = s05_app(test_url, OWNER_A, storage_dir=tmp_path / "storage")
    async with asgi_client(app) as client:
        space = await create_workspace(client, "S05 delete queued")
        source = await indexed_source(
            client, space["id"], kind="vacancy", title="A", content=CONTENT_A
        )
        created = await ask_question(
            client, space["id"], "Where is commercial RAG evaluation required?", "queued-del"
        )
        assert created.status_code == 202
        run_id = created.json()["run_id"]
        deleted = await client.delete(f"/api/v1/spaces/{space['id']}/sources/{source['id']}")
        assert deleted.status_code == 200
        factory_called = []

        def factory(settings, provider, model_id):
            factory_called.append(provider)
            return None

        outcomes = await run_run_steps(app, answer_model_factory=factory)
        assert outcomes == ["ready"]
        assert factory_called == []
        run = (await client.get(f"/api/v1/runs/{run_id}")).json()
        assert run["status"] == "ready"
        assert run["outcome"] == "insufficient_evidence"
        assert run["evidence_lost"] is False
        assert run["claims"] == [] and run["citations"] == []
        assert run["coverage"]["skipped"]["deleted"] == 1
        assert run["model_call_count"] == 0
        assert run["retrieval_config"]["selected_passages"] == 0
    await app.state.engine.dispose()


async def test_delete_source_scrubs_claims_citations_and_marks_loss(
    test_url: str, tmp_path
) -> None:
    app = s05_app(test_url, OWNER_A, storage_dir=tmp_path / "storage")
    async with asgi_client(app) as client:
        space = await create_workspace(client, "S05 delete ready")
        source_a = await indexed_source(
            client, space["id"], kind="vacancy", title="A", content=CONTENT_A
        )
        source_b = await indexed_source(
            client, space["id"], kind="vacancy", title="B", content=CONTENT_B
        )
        created = await ask_question(
            client,
            space["id"],
            "Where is commercial RAG pipeline evaluation required?",
            "delete-ready",
            top_k=2,
        )
        assert created.status_code == 202
        assert await run_run_steps(app) == ["ready"]
        run_id = created.json()["run_id"]
        before = (await client.get(f"/api/v1/runs/{run_id}")).json()
        assert {c["source_id"] for c in before["citations"]} == {source_a["id"], source_b["id"]}
        assert all(claim["text"] for claim in before["claims"])
        deleted = await client.delete(f"/api/v1/spaces/{space['id']}/sources/{source_a['id']}")
        assert deleted.status_code == 200
        after = (await client.get(f"/api/v1/runs/{run_id}")).json()
        assert after["status"] == "ready"
        assert after["outcome"] == before["outcome"]
        assert after["evidence_lost"] is True
        assert after["missing_evidence"] == []
        assert after["claims"]
        assert all(claim["status"] == "evidence_lost" for claim in after["claims"])
        assert all(claim["text"] is None for claim in after["claims"])
        assert all(claim["evidence_lost"] is True for claim in after["claims"])
        for citation in after["citations"]:
            if citation["source_id"] == source_a["id"]:
                assert citation["evidence_lost"] is True
                assert citation["quote"] is None
                assert citation["char_start"] is None
                assert citation["char_end"] is None
                assert citation["page"] is None
                assert citation["heading"] is None
                assert citation["content_hash"] is None
            else:
                assert citation["source_id"] == source_b["id"]
                assert citation["evidence_lost"] is False
                assert citation["quote"]
        verification = after["verification"]
        assert verification["status"] == "partially_lost"
        assert verification["citations_live"] == sum(
            1 for c in after["citations"] if c["source_id"] == source_b["id"]
        )
        assert verification["citations_lost"] == sum(
            1 for c in after["citations"] if c["source_id"] == source_a["id"]
        )
        assert verification["semantic_entailment"] == "not_evaluated"
        for citation in after["citations"]:
            passage = await client.get(
                f"/api/v1/versions/{citation['version_id']}/passages/{citation['chunk_id']}"
            )
            if citation["source_id"] == source_a["id"]:
                assert passage.status_code == 404
                assert passage.json()["code"] == "passage_not_found"
            else:
                assert passage.status_code == 200
        async with app.state.sessionmaker() as session:
            rows = list(
                (
                    await session.execute(
                        select(RunCitation).where(RunCitation.run_id == UUID(run_id))
                    )
                )
                .scalars()
                .all()
            )
            claims = list(
                (await session.execute(select(RunClaim).where(RunClaim.run_id == UUID(run_id))))
                .scalars()
                .all()
            )
            assert all(row.quote is None for row in rows if row.source_id == UUID(source_a["id"]))
            assert all(claim.text is None for claim in claims)
    await app.state.engine.dispose()


async def test_delete_selected_but_uncited_source_clears_all_free_text(
    test_url: str, tmp_path
) -> None:
    app = s05_app(test_url, OWNER_A, storage_dir=tmp_path / "storage")
    async with asgi_client(app) as client:
        space = await create_workspace(client, "S05 delete uncited")
        unrelated = await indexed_source(
            client, space["id"], kind="note", title="Unrelated", content=UNRELATED
        )
        cited = await indexed_source(
            client, space["id"], kind="vacancy", title="Cited", content=CONTENT_A
        )
        created = await ask_question(
            client,
            space["id"],
            "Where is commercial RAG pipeline evaluation required?",
            "delete-uncited",
            top_k=2,
        )
        assert created.status_code == 202
        assert await run_run_steps(app) == ["ready"]
        run_id = created.json()["run_id"]
        before = (await client.get(f"/api/v1/runs/{run_id}")).json()
        assert before["retrieval_config"]["selected_passages"] == 2
        assert set(before["retrieval_config"]["selected_chunk_ids"]) != set()
        assert {c["source_id"] for c in before["citations"]} == {cited["id"]}
        assert all(claim["text"] for claim in before["claims"])
        deleted = await client.delete(f"/api/v1/spaces/{space['id']}/sources/{unrelated['id']}")
        assert deleted.status_code == 200
        after = (await client.get(f"/api/v1/runs/{run_id}")).json()
        assert after["evidence_lost"] is True
        assert after["missing_evidence"] == []
        assert all(claim["status"] == "evidence_lost" for claim in after["claims"])
        assert all(claim["text"] is None for claim in after["claims"])
        assert after["citations"][0]["quote"]
        assert after["citations"][0]["evidence_lost"] is False
        assert after["verification"]["citations_live"] == 1
        assert after["verification"]["citations_lost"] == 0
        assert after["verification"]["status"] == "partially_lost"
    await app.state.engine.dispose()


async def test_delete_during_model_call_inserts_scrubbed_lost_rows_via_triggers(
    test_url: str, tmp_path
) -> None:
    with _StubLive() as stub:
        kwargs = live_settings(test_url, stub.base_url, job_lease_seconds=10)
        app = s05_app(test_url, OWNER_A, storage_dir=tmp_path / "storage", **kwargs)
        async with asgi_client(app) as client:
            space = await create_workspace(client, "S05 delete during call")
            source = await indexed_source(
                client, space["id"], kind="vacancy", title="A", content=CONTENT_A
            )
            candidate = (await _candidate(client, space["id"]))[0]
            draft = _draft_for(candidate)

            async def delete_in_model(call_number, request):
                response = await client.delete(
                    f"/api/v1/spaces/{space['id']}/sources/{source['id']}"
                )
                assert response.status_code == 200

            model = FakeAnswerModel(
                [provider_result(draft)],
                before_return=delete_in_model,
            )
            created = await ask_question(
                client, space["id"], "Where is commercial RAG evaluation required?", "inflight-del"
            )
            assert created.status_code == 202
            assert await run_run_steps(app, answer_model_factory=fake_factory(model)) == ["ready"]
            run_id = created.json()["run_id"]
            run = (await client.get(f"/api/v1/runs/{run_id}")).json()
            assert run["status"] == "ready"
            assert run["outcome"] == "answered"
            assert run["evidence_lost"] is True
            assert run["missing_evidence"] == []
            assert run["claims"] and all(
                claim["status"] == "evidence_lost" and claim["text"] is None
                for claim in run["claims"]
            )
            assert run["citations"] and all(
                citation["evidence_lost"] is True
                and citation["quote"] is None
                and citation["char_start"] is None
                for citation in run["citations"]
            )
            assert run["verification"]["status"] == "lost"
            assert run["verification"]["citations_live"] == 0
            assert run["verification"]["citations_lost"] == len(run["citations"])
            async with app.state.sessionmaker() as session:
                citations = list(
                    (
                        await session.execute(
                            select(RunCitation).where(RunCitation.run_id == UUID(run_id))
                        )
                    )
                    .scalars()
                    .all()
                )
                claims = list(
                    (await session.execute(select(RunClaim).where(RunClaim.run_id == UUID(run_id))))
                    .scalars()
                    .all()
                )
            assert citation_rows_shape(citations)
            assert claims and all(
                claim.status == "evidence_lost" and claim.text is None and claim.evidence_lost
                for claim in claims
            )
    await app.state.engine.dispose()


def citation_rows_shape(citations) -> bool:
    return (
        all(
            row.evidence_lost
            and row.quote is None
            and row.char_start is None
            and row.char_end is None
            and row.page is None
            and row.heading is None
            and row.content_hash is None
            and row.evidence_lost_at is not None
            for row in citations
        )
        and len(citations) >= 1
    )


async def test_repair_refused_after_source_delete_is_context_changed_no_orphan(
    test_url: str, tmp_path
) -> None:
    with _StubLive() as stub:
        kwargs = live_settings(test_url, stub.base_url, job_lease_seconds=10)
        app = s05_app(test_url, OWNER_A, storage_dir=tmp_path / "storage", **kwargs)
        async with asgi_client(app) as client:
            space = await create_workspace(client, "S05 repair changed")
            source = await indexed_source(
                client, space["id"], kind="vacancy", title="A", content=CONTENT_A
            )

            async def delete_in_model(call_number, request):
                response = await client.delete(
                    f"/api/v1/spaces/{space['id']}/sources/{source['id']}"
                )
                assert response.status_code == 200

            model = FakeAnswerModel(
                [provider_result({"invalid": "shape"})],
                before_return=delete_in_model,
            )
            created = await ask_question(
                client,
                space["id"],
                "Where is commercial RAG evaluation required?",
                "repair-changed",
            )
            assert created.status_code == 202
            assert await run_run_steps(app, answer_model_factory=fake_factory(model)) == ["failed"]
            run = (await client.get(f"/api/v1/runs/{created.json()['run_id']}")).json()
            assert run["error_code"] == "context_changed"
            assert run["error_details"] == ["invalid_schema"]
            assert len(model.requests) == 1
            assert run["model_call_count"] == 1
            assert len(run["calls"]) == 1
            assert run["calls"][0]["status"] == "completed"
            assert run["calls"][0]["outcome"] == "invalid_output"
            assert run["evidence_lost"] is False
            assert run["claims"] == [] and run["citations"] == []
    await app.state.engine.dispose()


async def test_failed_run_keeps_retrieval_metadata_and_usage(test_url: str, tmp_path) -> None:
    with _StubLive() as stub:
        kwargs = live_settings(test_url, stub.base_url)
        app = s05_app(test_url, OWNER_A, storage_dir=tmp_path / "storage", **kwargs)
        async with asgi_client(app) as client:
            space = await create_workspace(client, "S05 failed meta")
            await indexed_source(client, space["id"], kind="vacancy", title="A", content=CONTENT_A)
            from scout.rag import ModelCallError

            model = FakeAnswerModel([ModelCallError("model_unavailable", 9.0)])
            created = await ask_question(
                client, space["id"], "Where is commercial RAG evaluation required?", "failed-meta"
            )
            assert created.status_code == 202
            assert await run_run_steps(app, answer_model_factory=fake_factory(model)) == ["failed"]
            run = (await client.get(f"/api/v1/runs/{created.json()['run_id']}")).json()
            assert run["status"] == "failed"
            assert run["error_code"] == "model_unavailable"
            assert run["retryable"] is True
            assert run["evidence_lost"] is False
            assert run["claims"] == [] and run["citations"] == []
            assert run["retrieval_config"]["selected_chunk_ids"]
            assert run["retrieval_config"]["selected_passages"] >= 1
            assert run["corpus_revision"].startswith("sha256:")
            assert run["candidate_ids"]
            assert run["coverage"]["allowed_sources"] == 1
            assert run["usage"]["provider"] == "openai-compatible"
            assert run["usage"]["outcome"] == "model_unavailable"
            assert run["calls"][0]["status"] == "failed"
            assert run["calls"][0]["error_code"] == "model_unavailable"
            assert run["calls"][0]["latency_ms"] == 9.0
    await app.state.engine.dispose()


async def test_heartbeat_keeps_slow_model_alive_and_deadline_times_out(
    test_url: str, tmp_path
) -> None:
    with _StubLive() as stub:
        kwargs = live_settings(
            test_url,
            stub.base_url,
            job_lease_seconds=1,
            answer_model_timeout_seconds=10,
            question_run_timeout_seconds=10,
        )
        app = s05_app(test_url, OWNER_A, storage_dir=tmp_path / "storage", **kwargs)
        async with asgi_client(app) as client:
            space = await create_workspace(client, "S05 heartbeat")
            await indexed_source(client, space["id"], kind="vacancy", title="A", content=CONTENT_A)
            candidate = (await _candidate(client, space["id"]))[0]
            model = FakeAnswerModel([provider_result(_draft_for(candidate))], delay=1.8)
            created = await ask_question(
                client, space["id"], "Where is commercial RAG evaluation required?", "heartbeat"
            )
            assert created.status_code == 202
            outcomes = await run_run_steps(app, answer_model_factory=fake_factory(model))
            assert outcomes == ["ready"], outcomes
            assert len(model.requests) == 1
    await app.state.engine.dispose()

    with _StubLive() as stub:
        kwargs = live_settings(
            test_url,
            stub.base_url,
            job_lease_seconds=1,
            answer_model_timeout_seconds=10,
            question_run_timeout_seconds=1,
        )
        app = s05_app(test_url, OWNER_A, storage_dir=tmp_path / "deadline", **kwargs)
        async with asgi_client(app) as client:
            space = await create_workspace(client, "S05 deadline")
            await indexed_source(client, space["id"], kind="vacancy", title="A", content=CONTENT_A)
            model = FakeAnswerModel([provider_result({})], delay=2.5)
            created = await ask_question(
                client, space["id"], "Where is commercial RAG evaluation required?", "deadline-run"
            )
            assert created.status_code == 202
            outcomes = await run_run_steps(app, answer_model_factory=fake_factory(model))
            assert outcomes == ["failed"]
            run = (await client.get(f"/api/v1/runs/{created.json()['run_id']}")).json()
            assert run["error_code"] == "run_timeout"
            assert run["retryable"] is True
            assert run["calls"][0]["status"] == "failed"
            assert run["calls"][0]["outcome"] == "run_timeout"
            assert run["claims"] == []
    await app.state.engine.dispose()


async def test_stale_worker_after_lease_loss_cannot_save(test_url: str, tmp_path) -> None:
    with _StubLive() as stub:
        kwargs = live_settings(
            test_url,
            stub.base_url,
            job_lease_seconds=1,
            answer_model_timeout_seconds=10,
            question_run_timeout_seconds=20,
        )
        app = s05_app(test_url, OWNER_A, storage_dir=tmp_path / "storage", **kwargs)
        async with asgi_client(app) as client:
            space = await create_workspace(client, "S05 stale")
            await indexed_source(client, space["id"], kind="vacancy", title="A", content=CONTENT_A)
            candidate = (await _candidate(client, space["id"]))[0]
            release = asyncio.Event()

            async def block(call_number, request):
                release.set()
                await asyncio.sleep(1.6)

            model = FakeAnswerModel([provider_result(_draft_for(candidate))], before_return=block)
            created = await ask_question(
                client, space["id"], "Where is commercial RAG evaluation required?", "stale-run"
            )
            run_id = UUID(created.json()["run_id"])
            task = asyncio.create_task(run_run_steps(app, answer_model_factory=fake_factory(model)))
            await asyncio.wait_for(release.wait(), timeout=5)
            async with app.state.sessionmaker() as session, session.begin():
                await session.execute(
                    text(
                        "UPDATE question_runs SET lease_until = clock_timestamp() "
                        "- interval '1 second' WHERE id = :id"
                    ),
                    {"id": run_id},
                )
            outcomes = await asyncio.wait_for(task, timeout=10)
            assert outcomes == ["stale"], outcomes
            final = (await client.get(f"/api/v1/runs/{run_id}")).json()
            assert final["status"] == "failed"
            assert final["error_code"] == "model_call_ambiguous"
            assert final["claims"] == [] and final["citations"] == []
            assert final["calls"][0]["status"] == "ambiguous"
            assert len(model.requests) == 1
    await app.state.engine.dispose()


async def test_repair_reserved_crash_ambiguous_and_attempts_exhausted(
    test_url: str, tmp_path
) -> None:
    with _StubLive() as stub:
        kwargs = live_settings(
            test_url,
            stub.base_url,
            job_lease_seconds=5,
            question_run_timeout_seconds=20,
        )
        app = s05_app(test_url, OWNER_A, storage_dir=tmp_path / "storage", **kwargs)
        async with asgi_client(app) as client:
            space = await create_workspace(client, "S05 repair crash")
            await indexed_source(client, space["id"], kind="vacancy", title="A", content=CONTENT_A)
            model = FakeAnswerModel(
                [
                    provider_result({"bad": "shape"}),
                    asyncio.CancelledError(),
                ]
            )
            created = await ask_question(
                client, space["id"], "Where is commercial RAG evaluation required?", "repair-crash"
            )
            assert created.status_code == 202
            run_id = UUID(created.json()["run_id"])
            with pytest.raises(asyncio.CancelledError):
                await process_next_question_run(
                    app.state.sessionmaker,
                    app.state.settings,
                    answer_model_factory=fake_factory(model),
                )
            assert len(model.requests) == 2
            async with app.state.sessionmaker() as session, session.begin():
                await session.execute(
                    text(
                        "UPDATE question_runs SET lease_until = clock_timestamp() "
                        "- interval '1 second' WHERE id = :id"
                    ),
                    {"id": run_id},
                )
            assert await expire_due_question_runs(app.state.sessionmaker, app.state.settings) == 1
            run = (await client.get(f"/api/v1/runs/{run_id}")).json()
            assert run["status"] == "failed"
            assert run["error_code"] == "model_call_ambiguous"
            assert run["model_call_count"] == 2
            assert run["validation_attempts"] == 1
            assert run["calls"][0]["status"] == "completed"
            assert run["calls"][0]["outcome"] == "invalid_output"
            assert run["calls"][1]["status"] == "ambiguous"
            assert run["calls"][1]["outcome"] == "model_call_ambiguous"
            assert run["calls"][1]["kind"] == "repair"
            assert run["claims"] == [] and run["citations"] == []

            exhausted_created = await ask_question(
                client, space["id"], "Where is Python required?", "exhausted-run"
            )
            assert exhausted_created.status_code == 202
            exhausted_id = UUID(exhausted_created.json()["run_id"])
            async with app.state.sessionmaker() as session, session.begin():
                await session.execute(
                    text(
                        "UPDATE question_runs SET status='retrieving', attempt=max_attempts, "
                        "claim_epoch=1, lease_until=clock_timestamp() - interval '1 second', "
                        "deadline_at=clock_timestamp() + interval '60 seconds' "
                        "WHERE id = :id"
                    ),
                    {"id": exhausted_id},
                )
            assert await expire_due_question_runs(app.state.sessionmaker, app.state.settings) == 1
            exhausted = (await client.get(f"/api/v1/runs/{exhausted_id}")).json()
            assert exhausted["status"] == "failed"
            assert exhausted["error_code"] == "attempts_exhausted"
            assert exhausted["retryable"] is False
            assert exhausted["claims"] == []
    await app.state.engine.dispose()


async def test_abstained_run_evidence_loss_priority_and_shared_text(
    test_url: str, tmp_path
) -> None:
    app = s05_app(test_url, OWNER_A, storage_dir=tmp_path / "storage")
    async with asgi_client(app) as client:
        space = await create_workspace(client, "S05 lost abstain")
        unrelated = await indexed_source(
            client, space["id"], kind="note", title="Cooking", content="Tomato soup recipe."
        )
        created = await ask_question(
            client,
            space["id"],
            "Where is commercial RAG evaluation required?",
            "lost-abstain",
            source_ids=[unrelated["id"]],
        )
        assert created.status_code == 202
        assert await run_run_steps(app) == ["ready"]
        run_id = UUID(created.json()["run_id"])
        before = (await client.get(f"/api/v1/runs/{run_id}")).json()
        assert before["outcome"] == "insufficient_evidence"
        assert before["claims"] == [] and before["citations"] == []
        assert before["verification"]["status"] == "no_citations"
        assert before["evidence_lost"] is False
        deleted = await client.delete(f"/api/v1/spaces/{space['id']}/sources/{unrelated['id']}")
        assert deleted.status_code == 200
        after = (await client.get(f"/api/v1/runs/{run_id}")).json()
        assert after["evidence_lost"] is True
        assert after["missing_evidence"] == []
        assert after["verification"]["status"] == "lost"
        assert after["verification"]["citations_live"] == 0
        assert after["verification"]["citations_lost"] == 0

        shared = "Commercial RAG evaluation experience required for shared text."
        first = await indexed_source(
            client, space["id"], kind="vacancy", title="Shared A", content=shared
        )
        second = await indexed_source(
            client, space["id"], kind="vacancy", title="Shared B", content=shared
        )
        dup_run = await ask_question(
            client,
            space["id"],
            "Where is commercial RAG evaluation required?",
            "shared-dup",
            source_ids=[first["id"], second["id"]],
            top_k=2,
        )
        assert dup_run.status_code == 202
        assert await run_run_steps(app) == ["ready"]
        dup_id = dup_run.json()["run_id"]
        dup_before = (await client.get(f"/api/v1/runs/{dup_id}")).json()
        cited_source = dup_before["citations"][0]["source_id"]
        other_source = second["id"] if cited_source == first["id"] else first["id"]
        deleted_other = await client.delete(f"/api/v1/spaces/{space['id']}/sources/{other_source}")
        assert deleted_other.status_code == 200
        unaffected = (await client.get(f"/api/v1/runs/{dup_id}")).json()
        assert unaffected["evidence_lost"] is False
        assert unaffected["citations"][0]["quote"] == dup_before["citations"][0]["quote"]
        deleted_cited = await client.delete(f"/api/v1/spaces/{space['id']}/sources/{cited_source}")
        assert deleted_cited.status_code == 200
        lost = (await client.get(f"/api/v1/runs/{dup_id}")).json()
        assert lost["evidence_lost"] is True
        assert lost["citations"][0]["evidence_lost"] is True
        assert lost["citations"][0]["quote"] is None
        passage = await client.get(
            f"/api/v1/versions/{lost['citations'][0]['version_id']}"
            f"/passages/{lost['citations'][0]['chunk_id']}"
        )
        assert passage.status_code == 404
    await app.state.engine.dispose()


async def test_completion_lock_wait_is_bounded_by_deadline_and_saves_no_answer(
    test_url: str, tmp_path
) -> None:
    with _StubLive() as stub:
        kwargs = live_settings(
            test_url,
            stub.base_url,
            job_lease_seconds=10,
            answer_model_timeout_seconds=10,
            question_run_timeout_seconds=1,
        )
        app = s05_app(test_url, OWNER_A, storage_dir=tmp_path / "storage", **kwargs)
        async with asgi_client(app) as client:
            space = await create_workspace(client, "S05 locked completion")
            await indexed_source(client, space["id"], kind="vacancy", title="A", content=CONTENT_A)
            candidate = (await _candidate(client, space["id"]))[0]
            hold: dict[str, Any] = {}

            async def lock_workspace(call_number, request):
                session = app.state.sessionmaker()
                await session.__aenter__()
                tx = await session.begin()
                await session.execute(
                    text("SELECT id FROM workspaces WHERE id = :id FOR UPDATE"),
                    {"id": UUID(space["id"])},
                )
                hold["session"] = session
                hold["tx"] = tx

            model = FakeAnswerModel(
                [provider_result(_draft_for(candidate))],
                before_return=lock_workspace,
            )
            created = await ask_question(
                client, space["id"], "Where is commercial RAG evaluation required?", "locked-save"
            )
            assert created.status_code == 202
            run_id = UUID(created.json()["run_id"])
            started = time.perf_counter()
            outcomes = await asyncio.wait_for(
                run_run_steps(app, answer_model_factory=fake_factory(model)),
                timeout=5.0,
            )
            elapsed = time.perf_counter() - started
            assert elapsed < 3.5, elapsed
            assert outcomes == ["stale"]
            assert "session" in hold
            await hold["tx"].rollback()
            await hold["session"].__aexit__(None, None, None)
            await expire_due_question_runs(app.state.sessionmaker, app.state.settings)
            run = (await client.get(f"/api/v1/runs/{run_id}")).json()
            assert run["status"] == "failed"
            assert run["error_code"] == "model_call_ambiguous"
            assert run["claims"] == [] and run["citations"] == []
            assert len(model.requests) == 1
    await app.state.engine.dispose()


class _StubLive:
    def __init__(self) -> None:
        from tests.test_s05_live_provider import StubServer

        self.server = StubServer([{"status": 200, "body": _chat("{}")}])

    def set_behaviors(self, behaviors) -> None:
        self.server.behaviors[:] = behaviors

    @property
    def base_url(self) -> str:
        return self.server.base_url

    @property
    def records(self):
        return self.server.records

    def __enter__(self):
        self.server.__enter__()
        return self

    def __exit__(self, *args):
        self.server.__exit__(*args)


def _chat(content: str) -> dict:
    return {
        "id": "chatcmpl-stub",
        "object": "chat.completion",
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": content},
                "finish_reason": "stop",
            }
        ],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5},
    }
