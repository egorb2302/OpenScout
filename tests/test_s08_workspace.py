from datetime import UTC, datetime
from uuid import UUID, uuid4, uuid5

import pytest
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from scout.corpus.generator import load_corpus
from scout.db import build_engine, consistent_read_transaction
from scout.embedding import MODEL_NORMALIZATION_ID
from scout.evaluation.errors import EvaluationError
from scout.evaluation.ids import (
    EVALUATION_OWNER_ID,
    EVALUATION_WORKSPACE_ID,
    EVALUATION_WORKSPACE_TITLE,
    evaluation_source_id,
    evaluation_version_id,
)
from scout.evaluation.runner import run_evaluation
from scout.evaluation.workspace import prepare_evaluation_workspace
from scout.models import (
    Chunk,
    ChunkSlice,
    Content,
    Embedding,
    IndexGeneration,
    Source,
    SourceVersion,
    VersionIndexState,
    Workspace,
)
from scout.search import search_corpus
from scout.seed import seed_database
from tests.s02_support import OWNER_A, create_workspace, import_source
from tests.s05_support import s05_app
from tests.s08_support import make_eval_settings, prepare_eval_workspace
from tests.support import asgi_client


async def test_prepare_creates_hidden_preindexed_workspace_idempotently(
    test_url: str, tmp_path
) -> None:
    settings = make_eval_settings(test_url, tmp_path)
    first = await prepare_eval_workspace(settings)
    assert first["action"] == "created"
    assert first["sources"] == 40
    assert first["versions"] == 45
    assert first["chunks"] == first["embeddings"]
    assert first["chunks"] >= 40
    assert first["workspace_id"] == str(EVALUATION_WORKSPACE_ID)
    assert first["owner_id"] == str(EVALUATION_OWNER_ID)
    profile = first["index_profile"]
    assert profile["embedding_model"] == "local-hash-v1"
    assert profile["dimension"] == 384
    assert profile["metric"] == "cosine"
    assert profile["model_normalization"] == MODEL_NORMALIZATION_ID

    second = await prepare_eval_workspace(settings)
    assert second == {**first, "action": "unchanged"}

    engine = build_engine(test_url)
    try:
        async with AsyncSession(engine, expire_on_commit=False) as session:
            workspace = (
                await session.execute(
                    select(Workspace.owner_id, Workspace.title, Workspace.template).where(
                        Workspace.id == EVALUATION_WORKSPACE_ID
                    )
                )
            ).one()
            assert workspace.owner_id == EVALUATION_OWNER_ID
            assert workspace.title == EVALUATION_WORKSPACE_TITLE
            assert workspace.template == "custom"
            counts = {}
            for model in (
                Content,
                Source,
                SourceVersion,
                ChunkSlice,
                Chunk,
                Embedding,
                IndexGeneration,
                VersionIndexState,
            ):
                counts[model.__name__] = int(
                    (
                        await session.execute(
                            select(func.count())
                            .select_from(model)
                            .where(model.workspace_id == EVALUATION_WORKSPACE_ID)
                        )
                    ).scalar_one()
                )
            assert counts["Source"] == 40
            assert counts["SourceVersion"] == 45
            assert counts["ChunkSlice"] == 40
            assert counts["Chunk"] == first["chunks"]
            assert counts["Embedding"] == first["chunks"]
            assert counts["IndexGeneration"] == 40
            assert counts["VersionIndexState"] == 40
            assert counts["Content"] <= 45
            latest = {}
            for doc in load_corpus():
                current = latest.get(doc.slug)
                if current is None or doc.revision > current.revision:
                    latest[doc.slug] = doc
            sources = (
                (
                    await session.execute(
                        select(Source).where(Source.workspace_id == EVALUATION_WORKSPACE_ID)
                    )
                )
                .scalars()
                .all()
            )
            assert {item.slug for item in sources} == set(latest)
            for source in sources:
                doc = latest[source.slug]
                assert source.id == evaluation_source_id(source.slug)
                assert source.current_version_id == evaluation_version_id(doc.slug, doc.revision)
                assert source.owner_id == EVALUATION_OWNER_ID
                assert source.archived_at is None
                assert source.deleted_at is None
                assert source.excluded is False
            generations = (
                (
                    await session.execute(
                        select(IndexGeneration).where(
                            IndexGeneration.workspace_id == EVALUATION_WORKSPACE_ID
                        )
                    )
                )
                .scalars()
                .all()
            )
            for generation in generations:
                namespace = uuid5(generation.source_version_id, generation.index_config_id)
                assert generation.id == uuid5(namespace, "generation")
            chunks = await session.scalars(
                select(Chunk).where(Chunk.workspace_id == EVALUATION_WORKSPACE_ID)
            )
            for chunk in chunks:
                namespace = uuid5(chunk.source_version_id, profile["index_config_id"])
                assert chunk.id == uuid5(namespace, f"chunk:{chunk.position}")
            assert {item.stage for item in generations} == {"ready"}
            assert {item.index_config_id for item in generations} == {profile["index_config_id"]}
            assert {item.embedding_model for item in generations} == {"local-hash-v1"}
            assert {item.dimension for item in generations} == {384}
            assert {item.metric for item in generations} == {"cosine"}
            assert {item.normalization for item in generations} == {MODEL_NORMALIZATION_ID}
    finally:
        await engine.dispose()

    app = s05_app(test_url, OWNER_A, storage_dir=tmp_path / "storage")
    async with asgi_client(app) as client:
        listing = await client.get("/api/v1/spaces?limit=100&offset=0")
        assert listing.status_code == 200, listing.text
        ids = {item["id"] for item in listing.json()["items"]}
        assert str(EVALUATION_WORKSPACE_ID) not in ids
        hidden = await client.get(f"/api/v1/spaces/{EVALUATION_WORKSPACE_ID}")
        assert hidden.status_code in {403, 404}
    await app.state.engine.dispose()


async def test_prepare_leaves_demo_and_user_workspaces_untouched(test_url: str, tmp_path) -> None:
    seeded = await seed_database(test_url)
    assert seeded["ok"] is True
    settings = make_eval_settings(test_url, tmp_path)
    atom = await prepare_eval_workspace(settings)
    assert atom["action"] == "created"
    app = s05_app(test_url, OWNER_A, storage_dir=tmp_path / "storage")
    async with asgi_client(app) as client:
        before = await client.get("/api/v1/spaces?limit=100&offset=0")
        assert before.status_code == 200
        created = await client.post(
            "/api/v1/spaces",
            json={"title": "S08 user workspace", "template": "custom"},
        )
        assert created.status_code == 201
        user_space_id = UUID(created.json()["id"])
        after = await client.get("/api/v1/spaces?limit=100&offset=0")
        assert after.status_code == 200
        ids = {UUID(item["id"]) for item in after.json()["items"]}
        assert EVALUATION_WORKSPACE_ID not in ids
        assert user_space_id in ids
    engine = build_engine(test_url)
    try:
        async with AsyncSession(engine, expire_on_commit=False) as session:
            from scout.corpus.ids import DEMO_WORKSPACE_ID

            demo_sources = int(
                (
                    await session.execute(
                        select(func.count())
                        .select_from(Source)
                        .where(Source.workspace_id == DEMO_WORKSPACE_ID)
                    )
                ).scalar_one()
            )
            demo_versions = int(
                (
                    await session.execute(
                        select(func.count())
                        .select_from(SourceVersion)
                        .where(SourceVersion.workspace_id == DEMO_WORKSPACE_ID)
                    )
                ).scalar_one()
            )
            demo_chunks = int(
                (
                    await session.execute(
                        select(func.count())
                        .select_from(Chunk)
                        .where(Chunk.workspace_id == DEMO_WORKSPACE_ID)
                    )
                ).scalar_one()
            )
            assert demo_sources == 40
            assert demo_versions == 45
            assert demo_chunks == 0
            user_sources = int(
                (
                    await session.execute(
                        select(func.count())
                        .select_from(Source)
                        .where(Source.workspace_id == user_space_id)
                    )
                ).scalar_one()
            )
            assert user_sources == 0
    finally:
        await engine.dispose()
    await app.state.engine.dispose()


async def test_prepare_fails_closed_on_inconsistent_workspace_without_mutation(
    test_url: str, tmp_path
) -> None:
    settings = make_eval_settings(test_url, tmp_path)
    await prepare_eval_workspace(settings)
    engine = build_engine(test_url)
    try:
        async with engine.begin() as session:
            await session.execute(
                update(Workspace)
                .where(Workspace.id == EVALUATION_WORKSPACE_ID)
                .values(title="Tampered workspace")
            )
        with pytest.raises(EvaluationError) as error:
            async with AsyncSession(engine, expire_on_commit=False) as session:
                await prepare_evaluation_workspace(session, settings)
        assert error.value.code == "evaluation_workspace_inconsistent"
        async with AsyncSession(engine, expire_on_commit=False) as session:
            workspace_title = (
                await session.execute(
                    select(Workspace.title).where(Workspace.id == EVALUATION_WORKSPACE_ID)
                )
            ).scalar_one()
            assert workspace_title == "Tampered workspace"
        async with engine.begin() as session:
            await session.execute(
                update(Workspace)
                .where(Workspace.id == EVALUATION_WORKSPACE_ID)
                .values(title=EVALUATION_WORKSPACE_TITLE)
            )
            await session.execute(
                update(Source)
                .where(Source.id == evaluation_source_id("vacancy-001"))
                .values(title="Tampered source title")
            )
        async with AsyncSession(engine, expire_on_commit=False) as session:
            with pytest.raises(EvaluationError) as error:
                await prepare_evaluation_workspace(session, settings)
            assert error.value.code == "evaluation_workspace_inconsistent"
        async with AsyncSession(engine, expire_on_commit=False) as session:
            source_title = (
                await session.execute(
                    select(Source.title).where(Source.id == evaluation_source_id("vacancy-001"))
                )
            ).scalar_one()
            assert source_title == "Tampered source title"
    finally:
        await engine.dispose()


async def test_run_fails_closed_without_prepared_workspace_and_writes_no_mutation(
    test_url: str, tmp_path
) -> None:
    settings = make_eval_settings(test_url, tmp_path)
    output = tmp_path / "unprepared"
    result = await run_evaluation(
        settings,
        output_dir=output,
        run_id=uuid4(),
        answer_model="demo",
    )
    assert result["exit_code"] == 2
    assert result["run_status"] == "failed"
    assert result["error_code"] == "evaluation_corpus_unavailable"
    artifact = result["artifact"]
    assert artifact["run_status"] == "failed"
    assert artifact["errors"] == ["evaluation_corpus_unavailable"]
    assert artifact["retrieval"] == {}
    assert artifact["answers"] == {}
    assert "passed" not in artifact
    assert "passed" not in (output / "evaluation-run.json").read_text(encoding="utf-8")
    assert (output / "traces.jsonl").exists()
    assert (output / "evaluation-report.md").exists()
    events = [
        __import__("json").loads(line)
        for line in (output / "traces.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert [item["event"] for item in events] == ["run_started", "run_failed"]
    engine = build_engine(test_url)
    try:
        async with AsyncSession(engine, expire_on_commit=False) as session:
            count = int(
                (await session.execute(select(func.count()).select_from(Workspace))).scalar_one()
            )
            assert count == 0
    finally:
        await engine.dispose()


async def test_decoy_workspace_with_identical_content_never_appears_in_exploration_scope(
    test_url: str, tmp_path
) -> None:
    from scout.corpus.generator import load_corpus

    settings = make_eval_settings(test_url, tmp_path)
    await prepare_eval_workspace(settings)
    docs = {doc.slug: doc for doc in load_corpus() if doc.revision == 1}
    decoy_doc = docs["vacancy-001"]
    app = s05_app(test_url, OWNER_A, storage_dir=tmp_path / "storage")
    async with asgi_client(app) as client:
        space = await create_workspace(client, "S08 decoy workspace")
        decoy = await import_source(
            client,
            space["id"],
            kind=decoy_doc.kind,
            title=decoy_doc.title,
            content=decoy_doc.content,
        )
        decoy_source_id = UUID(decoy["id"])
    engine = build_engine(test_url)
    try:
        async with (
            AsyncSession(engine, expire_on_commit=False) as session,
            consistent_read_transaction(session),
        ):
            result = await search_corpus(
                session,
                settings,
                EVALUATION_WORKSPACE_ID,
                EVALUATION_OWNER_ID,
                "Python experience required",
                None,
                None,
                limit=10,
                strategy="hybrid",
                reranker="none",
                include_query_terms=False,
            )
            assert result.candidates
            for candidate in result.candidates:
                assert candidate.source_id != decoy_source_id
                assert candidate.source_id in {evaluation_source_id(slug) for slug in docs}
        async with AsyncSession(engine, expire_on_commit=False) as session:
            decoy_content = (
                (
                    await session.execute(
                        select(Content.normalized_text).where(
                            Content.workspace_id == UUID(space["id"])
                        )
                    )
                )
                .scalars()
                .all()
            )
            assert decoy_content
            decoy_chunks = int(
                (
                    await session.execute(
                        select(func.count())
                        .select_from(Chunk)
                        .where(Chunk.workspace_id == UUID(space["id"]))
                    )
                ).scalar_one()
            )
            assert decoy_chunks > 0
    finally:
        await engine.dispose()
    await app.state.engine.dispose()


async def test_prepare_fails_closed_on_corrupted_chunk_and_lexical_payload(
    test_url: str, tmp_path
) -> None:
    settings = make_eval_settings(test_url, tmp_path)
    await prepare_eval_workspace(settings)
    engine = build_engine(test_url)
    try:
        async with engine.begin() as session:
            await session.execute(text("SET LOCAL session_replication_role = 'replica'"))
            chunk_id = (
                await session.execute(
                    select(Chunk.id)
                    .where(Chunk.workspace_id == EVALUATION_WORKSPACE_ID)
                    .order_by(Chunk.id.asc())
                    .limit(1)
                )
            ).scalar_one()
            await session.execute(
                update(Chunk).where(Chunk.id == chunk_id).values(lexical_text="tampered")
            )
        async with AsyncSession(engine, expire_on_commit=False) as session:
            with pytest.raises(EvaluationError) as error:
                await prepare_evaluation_workspace(session, settings)
            assert error.value.code == "evaluation_workspace_inconsistent"
        result = await run_evaluation(
            settings, output_dir=tmp_path / "tampered-lexical", run_id=uuid4()
        )
        assert result["exit_code"] == 2
        assert result["error_code"] == "evaluation_corpus_unavailable"
        async with AsyncSession(engine, expire_on_commit=False) as session:
            lexical_text = (
                await session.execute(select(Chunk.lexical_text).where(Chunk.id == chunk_id))
            ).scalar_one()
            assert lexical_text == "tampered"
    finally:
        await engine.dispose()


async def test_run_fails_closed_on_missing_chunk(test_url: str, tmp_path) -> None:
    settings = make_eval_settings(test_url, tmp_path)
    await prepare_eval_workspace(settings)
    engine = build_engine(test_url)
    try:
        async with engine.begin() as session:
            await session.execute(text("SET LOCAL session_replication_role = 'replica'"))
            chunk_id = (
                await session.execute(
                    select(Chunk.id)
                    .where(Chunk.workspace_id == EVALUATION_WORKSPACE_ID)
                    .order_by(Chunk.id.asc())
                    .limit(1)
                )
            ).scalar_one()
            await session.execute(delete(Chunk).where(Chunk.id == chunk_id))
        output = tmp_path / "missing-chunk"
        result = await run_evaluation(settings, output_dir=output, run_id=uuid4())
        assert result["exit_code"] == 2
        assert result["error_code"] == "evaluation_corpus_unavailable"
        assert result["artifact"]["retrieval"] == {}
        async with AsyncSession(engine, expire_on_commit=False) as session:
            with pytest.raises(EvaluationError) as error:
                await prepare_evaluation_workspace(session, settings)
            assert error.value.code == "evaluation_workspace_inconsistent"
    finally:
        await engine.dispose()


async def test_run_fails_closed_on_missing_embedding_and_mixed_profile(
    test_url: str, tmp_path
) -> None:
    settings = make_eval_settings(test_url, tmp_path)
    await prepare_eval_workspace(settings)
    engine = build_engine(test_url)
    try:
        async with engine.begin() as session:
            await session.execute(text("SET LOCAL session_replication_role = 'replica'"))
            embedding_id = (
                await session.execute(
                    select(Embedding.id)
                    .where(Embedding.workspace_id == EVALUATION_WORKSPACE_ID)
                    .order_by(Embedding.id.asc())
                    .limit(1)
                )
            ).scalar_one()
            await session.execute(delete(Embedding).where(Embedding.id == embedding_id))
        output = tmp_path / "missing-embedding"
        result = await run_evaluation(settings, output_dir=output, run_id=uuid4())
        assert result["exit_code"] == 2
        assert result["error_code"] == "evaluation_corpus_unavailable"
        assert result["artifact"]["retrieval"] == {}
        async with AsyncSession(engine, expire_on_commit=False) as session:
            with pytest.raises(EvaluationError) as error:
                await prepare_evaluation_workspace(session, settings)
            assert error.value.code == "evaluation_workspace_inconsistent"
    finally:
        await engine.dispose()
    engine = build_engine(test_url)
    try:
        async with engine.begin() as session:
            await session.execute(text("SET LOCAL session_replication_role = 'replica'"))
            await session.execute(
                update(IndexGeneration)
                .where(IndexGeneration.workspace_id == EVALUATION_WORKSPACE_ID)
                .values(dimension=128)
            )
        output = tmp_path / "mixed-profile"
        result = await run_evaluation(settings, output_dir=output, run_id=uuid4())
        assert result["exit_code"] == 2
        assert result["error_code"] == "evaluation_corpus_unavailable"
        assert result["artifact"]["retrieval"] == {}
    finally:
        await engine.dispose()


async def test_run_fails_closed_when_evaluation_workspace_incomplete(
    test_url: str, tmp_path
) -> None:
    settings = make_eval_settings(test_url, tmp_path)
    await prepare_eval_workspace(settings)
    engine = build_engine(test_url)
    try:
        async with engine.begin() as session:
            source_id = evaluation_source_id("vacancy-001")
            await session.execute(
                update(Source).where(Source.id == source_id).values(archived_at=datetime.now(UTC))
            )
    finally:
        await engine.dispose()
    output = tmp_path / "incomplete"
    result = await run_evaluation(settings, output_dir=output, run_id=uuid4())
    assert result["exit_code"] == 2
    assert result["error_code"] == "evaluation_corpus_unavailable"
    assert result["artifact"]["retrieval"] == {}
    assert result["artifact"]["model_evaluation"]["live_model"]["status"] == "not_run"
    engine = build_engine(test_url)
    try:
        async with AsyncSession(engine, expire_on_commit=False) as session:
            archived_at = (
                await session.execute(
                    select(Source.archived_at).where(
                        Source.id == evaluation_source_id("vacancy-001")
                    )
                )
            ).scalar_one()
            assert archived_at is not None
    finally:
        await engine.dispose()
