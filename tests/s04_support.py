from typing import Any

from fastapi import FastAPI

from scout.embedding import EmbeddingModel
from scout.worker import process_next_generation


async def run_generation_steps(
    app: FastAPI,
    *,
    steps: int = 10,
    embedding_model: EmbeddingModel | None = None,
) -> list[str]:
    outcomes: list[str] = []
    for _ in range(steps):
        outcome = await process_next_generation(
            app.state.sessionmaker,
            app.state.settings,
            embedding_model=embedding_model,
        )
        if outcome is None:
            break
        outcomes.append(outcome)
    return outcomes


async def run_all_worker_steps(
    app: FastAPI,
    *,
    steps: int = 10,
    embedding_model: EmbeddingModel | None = None,
) -> list[str]:
    from scout.storage import Storage
    from scout.worker import process_next_job

    outcomes: list[str] = []
    storage = Storage(app.state.settings.storage_dir)
    for _ in range(steps):
        job_outcome = await process_next_job(
            app.state.sessionmaker,
            storage,
            app.state.settings,
            embedding_model=embedding_model,
        )
        generation_outcome = await process_next_generation(
            app.state.sessionmaker,
            app.state.settings,
            embedding_model=embedding_model,
        )
        if job_outcome is None and generation_outcome is None:
            break
        if job_outcome is not None:
            outcomes.append(job_outcome)
        if generation_outcome is not None:
            outcomes.append(generation_outcome)
    return outcomes


async def generation_rows(app: FastAPI) -> list[Any]:
    from sqlalchemy import select

    from scout.models import IndexGeneration

    async with app.state.sessionmaker() as session:
        return list(
            (
                await session.execute(
                    select(IndexGeneration).order_by(
                        IndexGeneration.created_at.asc(), IndexGeneration.id.asc()
                    )
                )
            )
            .scalars()
            .all()
        )
