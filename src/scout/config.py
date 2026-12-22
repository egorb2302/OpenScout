from pathlib import Path
from typing import Literal, Self
from uuid import UUID

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from scout.corpus.ids import LOCAL_OWNER_ID


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="SCOUT_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    mode: Literal["demo", "live"] = "demo"
    database_url: str = "postgresql+asyncpg://scout:scout@127.0.0.1:55432/scout"
    test_database_url: str | None = None
    demo_source_delay_ms: int = Field(default=0, ge=0, le=10000)
    log_level: str = "INFO"
    owner_id: UUID = LOCAL_OWNER_ID
    storage_dir: Path = Path(".local/scout-storage")
    job_lease_seconds: int = Field(default=30, ge=1, le=3600)
    job_max_attempts: int = Field(default=3, ge=1, le=10)
    parse_timeout_seconds: float = Field(default=20.0, gt=0, le=120)
    worker_poll_seconds: float = Field(default=1.0, gt=0, le=60)
    orphan_reconcile_seconds: int = Field(default=300, ge=0, le=3600)
    storage_orphan_grace_seconds: int = Field(default=3600, ge=1, le=86400)
    storage_tmp_grace_seconds: int = Field(default=3600, ge=1, le=86400)
    embedding_model: str = "local-hash-v1"
    embedding_dimension: int = Field(default=384, ge=8, le=2048)
    chunk_max_tokens: int = Field(default=450, ge=250, le=800)
    chunk_overlap_tokens: int = Field(default=60, ge=0, le=60)
    embedding_cache_batch_size: int = Field(default=64, ge=1, le=256)

    @model_validator(mode="after")
    def validate_index_config(self) -> Self:
        if self.embedding_model != "local-hash-v1":
            raise ValueError("Unsupported embedding model")
        if self.chunk_overlap_tokens >= self.chunk_max_tokens:
            raise ValueError("Chunk overlap must be smaller than max tokens")
        return self
