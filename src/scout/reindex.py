import argparse
import asyncio
import json
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from scout.config import Settings
from scout.db import build_engine, build_sessionmaker
from scout.indexing import IndexConfig, IndexConfigError, resolve_index_config
from scout.models import IndexGeneration, Source, VersionIndexState, Workspace


async def _state_snapshot(
    session: AsyncSession,
    workspace_id: UUID,
    source_version_id: UUID,
) -> tuple[UUID | None, int]:
    state = (
        await session.execute(
            select(VersionIndexState)
            .where(
                VersionIndexState.workspace_id == workspace_id,
                VersionIndexState.source_version_id == source_version_id,
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if state is None:
        return (None, 0)
    return (state.active_generation_id, int(state.activation_revision))


async def _queue_one(
    session: AsyncSession,
    source: Source,
    config: IndexConfig,
    *,
    activate: bool,
    max_attempts: int,
    dry_run: bool,
) -> dict[str, Any]:
    from scout.indexing import _now

    workspace = (
        await session.execute(
            select(Workspace)
            .where(Workspace.id == source.workspace_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one()
    locked_source = (
        await session.execute(
            select(Source)
            .where(Source.id == source.id, Source.workspace_id == workspace.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one()
    if locked_source.current_version_id is None or locked_source.deleted_at is not None:
        return {"action": "skipped_no_version", "source_id": str(locked_source.id)}
    if locked_source.archived_at is not None:
        return {"action": "skipped_archived", "source_id": str(locked_source.id)}
    version_id = locked_source.current_version_id
    generation = (
        await session.execute(
            select(IndexGeneration)
            .where(
                IndexGeneration.workspace_id == workspace.id,
                IndexGeneration.source_version_id == version_id,
                IndexGeneration.index_config_id == config.config_id,
            )
            .with_for_update()
        )
    ).scalar_one_or_none()
    if dry_run:
        if generation is None:
            action = "would_queue"
        elif generation.stage == "ready":
            action = "would_activate" if activate else "reuse_ready"
        elif generation.stage == "failed":
            action = "would_requeue"
        else:
            action = "reuse_building"
        return {
            "action": action,
            "source_id": str(locked_source.id),
            "source_version_id": str(version_id),
            "generation_id": str(generation.id) if generation is not None else None,
            "index_config_id": config.config_id,
        }
    now = _now()
    if generation is None:
        expected_id, expected_revision = (
            await _state_snapshot(session, workspace.id, version_id) if activate else (None, None)
        )
        generation = IndexGeneration(
            id=uuid4(),
            workspace_id=workspace.id,
            owner_id=workspace.owner_id,
            source_id=locked_source.id,
            source_version_id=version_id,
            index_config_id=config.config_id,
            embedding_model=config.embedding_model,
            dimension=config.dimension,
            metric=config.metric,
            tokenizer_id=config.tokenizer_id,
            chunker_revision=config.chunker_revision,
            max_tokens=config.max_tokens,
            overlap_tokens=config.overlap_tokens,
            normalization=config.model_normalization,
            stage="queued",
            error_code=None,
            attempt=0,
            max_attempts=max_attempts,
            claim_epoch=0,
            lease_until=None,
            lease_renewed_at=None,
            checkpoint={},
            chunk_slice_id=None,
            chunk_count=0,
            embedding_count=0,
            model_input_count=0,
            activate_on_ready=activate,
            expected_active_generation_id=expected_id,
            expected_activation_revision=expected_revision,
            created_at=now,
            updated_at=now,
            completed_at=None,
        )
        session.add(generation)
        await session.flush()
        return {
            "action": "queued",
            "source_id": str(locked_source.id),
            "source_version_id": str(version_id),
            "generation_id": str(generation.id),
            "index_config_id": config.config_id,
        }
    if generation.stage == "ready":
        if not activate:
            return {
                "action": "reuse_ready",
                "source_id": str(locked_source.id),
                "source_version_id": str(version_id),
                "generation_id": str(generation.id),
                "index_config_id": config.config_id,
            }
        state = (
            await session.execute(
                select(VersionIndexState)
                .where(
                    VersionIndexState.workspace_id == workspace.id,
                    VersionIndexState.source_id == locked_source.id,
                    VersionIndexState.source_version_id == version_id,
                )
                .with_for_update()
            )
        ).scalar_one_or_none()
        if state is None:
            session.add(
                VersionIndexState(
                    source_version_id=generation.source_version_id,
                    workspace_id=workspace.id,
                    source_id=locked_source.id,
                    active_generation_id=generation.id,
                    activation_revision=1,
                    updated_at=now,
                )
            )
        else:
            state.active_generation_id = generation.id
            state.activation_revision = int(state.activation_revision) + 1
            state.updated_at = now
        await session.flush()
        return {
            "action": "activated",
            "source_id": str(locked_source.id),
            "source_version_id": str(version_id),
            "generation_id": str(generation.id),
            "index_config_id": config.config_id,
        }
    if generation.stage == "failed":
        generation.stage = "queued"
        generation.attempt = 0
        generation.error_code = None
        generation.lease_until = None
        generation.lease_renewed_at = None
        generation.completed_at = None
        generation.updated_at = now
        generation.activate_on_ready = activate
        if activate:
            expected_id, expected_revision = await _state_snapshot(
                session, workspace.id, version_id
            )
            generation.expected_active_generation_id = expected_id
            generation.expected_activation_revision = expected_revision
        else:
            generation.expected_active_generation_id = None
            generation.expected_activation_revision = None
        await session.flush()
        return {
            "action": "requeued",
            "source_id": str(locked_source.id),
            "source_version_id": str(version_id),
            "generation_id": str(generation.id),
            "index_config_id": config.config_id,
        }
    if activate:
        generation.activate_on_ready = True
        expected_id, expected_revision = await _state_snapshot(session, workspace.id, version_id)
        generation.expected_active_generation_id = expected_id
        generation.expected_activation_revision = expected_revision
        generation.updated_at = now
        await session.flush()
    return {
        "action": "reuse_building",
        "source_id": str(locked_source.id),
        "source_version_id": str(version_id),
        "generation_id": str(generation.id),
        "index_config_id": config.config_id,
    }


async def run_reindex(
    settings: Settings,
    *,
    all_workspaces: bool,
    workspace_id: UUID | None,
    source_id: UUID | None,
    dimension: int | None,
    activate: bool,
    dry_run: bool,
) -> dict[str, Any]:
    overrides: dict[str, Any] = {}
    if dimension is not None:
        overrides["dimension"] = dimension
    try:
        config = resolve_index_config(settings, overrides)
    except IndexConfigError as exc:
        raise SystemExit(
            json.dumps({"error": exc.message, "field": exc.field}, ensure_ascii=False)
        ) from exc
    engine = build_engine(settings.database_url)
    sessionmaker = build_sessionmaker(engine)
    items: list[dict[str, Any]] = []
    try:
        async with sessionmaker() as session:
            if workspace_id is not None:
                workspace_exists = (
                    await session.execute(select(Workspace.id).where(Workspace.id == workspace_id))
                ).scalar_one_or_none()
                if workspace_exists is None:
                    raise SystemExit(
                        json.dumps({"error": "workspace_not_found"}, ensure_ascii=False)
                    )
            elif not all_workspaces:
                raise SystemExit("Specify --all, --workspace UUID, or --source UUID")
            if source_id is not None and workspace_id is None:
                raise SystemExit("--source requires --workspace")
            source_query = select(Source).where(Source.current_version_id.is_not(None))
            if workspace_id is not None:
                source_query = source_query.where(Source.workspace_id == workspace_id).order_by(
                    Source.created_at, Source.id
                )
            else:
                source_query = source_query.join(
                    Workspace, Workspace.id == Source.workspace_id
                ).order_by(
                    Workspace.created_at,
                    Workspace.id,
                    Source.created_at,
                    Source.id,
                )
            if source_id is not None:
                source_query = source_query.where(Source.id == source_id)
            targets = list((await session.execute(source_query)).scalars().all())
            if source_id is not None and not targets:
                raise SystemExit(json.dumps({"error": "source_not_found"}, ensure_ascii=False))
            if dry_run:
                for source in targets:
                    items.append(
                        await _queue_one(
                            session,
                            source,
                            config,
                            activate=activate,
                            max_attempts=settings.job_max_attempts,
                            dry_run=True,
                        )
                    )
            target_ids = [source.id for source in targets]
        if not dry_run:
            for target_id in target_ids:
                async with sessionmaker() as write_session, write_session.begin():
                    source_copy = (
                        await write_session.execute(select(Source).where(Source.id == target_id))
                    ).scalar_one()
                    items.append(
                        await _queue_one(
                            write_session,
                            source_copy,
                            config,
                            activate=activate,
                            max_attempts=settings.job_max_attempts,
                            dry_run=False,
                        )
                    )
    finally:
        await engine.dispose()
    counts: dict[str, int] = {}
    for item in items:
        action = str(item["action"])
        counts[action] = counts.get(action, 0) + 1
    return {
        "dry_run": dry_run,
        "index_config_id": config.config_id,
        "dimension": config.dimension,
        "activate": activate,
        "counts": counts,
        "items": items,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m scout.reindex")
    parser.add_argument("--all", action="store_true")
    parser.add_argument("--workspace", type=UUID)
    parser.add_argument("--source", type=UUID)
    parser.add_argument("--dimension", type=int)
    parser.add_argument("--activate", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    if args.all and args.workspace is not None:
        parser.error("Use either --all or --workspace")
    if not args.all and args.workspace is None:
        parser.error("Specify --all or --workspace")
    result = asyncio.run(
        run_reindex(
            Settings(),
            all_workspaces=args.all,
            workspace_id=args.workspace,
            source_id=args.source,
            dimension=args.dimension,
            activate=args.activate,
            dry_run=args.dry_run,
        )
    )
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
