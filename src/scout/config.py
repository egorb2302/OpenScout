from pathlib import Path
from typing import Literal, Self
from urllib.parse import urlsplit
from uuid import UUID

from pydantic import Field, SecretStr, field_validator, model_validator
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
    web_dist_dir: Path = Path("web/dist")
    job_lease_seconds: int = Field(default=30, ge=1, le=3600)
    job_max_attempts: int = Field(default=3, ge=1, le=10)
    parse_timeout_seconds: float = Field(default=20.0, gt=0, le=120, allow_inf_nan=False)
    worker_poll_seconds: float = Field(default=1.0, gt=0, le=60, allow_inf_nan=False)
    orphan_reconcile_seconds: int = Field(default=300, ge=0, le=3600)
    storage_orphan_grace_seconds: int = Field(default=3600, ge=1, le=86400)
    storage_tmp_grace_seconds: int = Field(default=3600, ge=1, le=86400)
    embedding_model: str = "local-hash-v1"
    embedding_dimension: int = Field(default=384, ge=8, le=2048)
    chunk_max_tokens: int = Field(default=450, ge=250, le=800)
    chunk_overlap_tokens: int = Field(default=60, ge=0, le=60)
    embedding_cache_batch_size: int = Field(default=64, ge=1, le=256)
    question_max_attempts: int = Field(default=3, ge=1, le=10)
    answer_model_timeout_seconds: float = Field(default=20.0, gt=0, le=120, allow_inf_nan=False)
    question_run_timeout_seconds: int = Field(default=60, ge=1, le=600)
    rag_context_max_tokens: int = Field(default=1800, ge=600, le=8000)
    live_model_base_url: str | None = None
    live_model_api_key: SecretStr | None = None
    live_model_id: str | None = None
    live_model_max_input_tokens: int = Field(default=24000, ge=1024, le=64000)
    live_model_max_output_tokens: int = Field(default=1000, ge=64, le=8000)
    live_model_max_cost_usd: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    live_model_chat_overhead_tokens: int | None = Field(default=None, ge=64, le=8192)
    live_model_input_cost_per_mtok: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    live_model_output_cost_per_mtok: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    langfuse_enabled: bool = False
    langfuse_base_url: str | None = None
    langfuse_project_id: str | None = None
    langfuse_secret_key: SecretStr | None = None
    langfuse_timeout_seconds: float = Field(default=5.0, ge=0.5, le=30, allow_inf_nan=False)

    @field_validator(
        "live_model_base_url",
        "live_model_id",
        "live_model_max_cost_usd",
        "live_model_chat_overhead_tokens",
        "live_model_input_cost_per_mtok",
        "live_model_output_cost_per_mtok",
        "langfuse_base_url",
        "langfuse_project_id",
        "langfuse_secret_key",
        mode="before",
    )
    @classmethod
    def empty_optional_to_none(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @model_validator(mode="after")
    def validate_index_config(self) -> Self:
        if self.embedding_model != "local-hash-v1":
            raise ValueError("Unsupported embedding model")
        if self.chunk_overlap_tokens >= self.chunk_max_tokens:
            raise ValueError("Chunk overlap must be smaller than max tokens")
        if self.live_model_base_url is not None:
            url = self.live_model_base_url.strip()
            if not url or any(char.isspace() for char in url):
                raise ValueError("Invalid live model base URL")
            parsed = urlsplit(url)
            if parsed.username is not None or parsed.password is not None:
                raise ValueError("Live model base URL must not contain credentials")
            if parsed.query or parsed.fragment:
                raise ValueError("Live model base URL must not contain query or fragment")
            if parsed.scheme not in {"http", "https"} or not parsed.hostname:
                raise ValueError("Invalid live model base URL")
            try:
                port = parsed.port
            except ValueError:
                raise ValueError("Invalid live model base URL") from None
            if port is not None and not (1 <= port <= 65535):
                raise ValueError("Invalid live model base URL")
            if parsed.scheme == "http" and parsed.hostname not in {"127.0.0.1", "localhost", "::1"}:
                raise ValueError("Live model base URL must use HTTPS except loopback")
            self.live_model_base_url = url.rstrip("/")
        if (
            self.live_model_api_key is not None
            and not self.live_model_api_key.get_secret_value().strip()
        ):
            self.live_model_api_key = None
        if self.live_model_id is not None:
            stripped_id = self.live_model_id.strip()
            if not stripped_id:
                self.live_model_id = None
            elif len(stripped_id) > 200:
                raise ValueError("Invalid live model id")
            else:
                self.live_model_id = stripped_id
        if self.langfuse_base_url is not None:
            url = self.langfuse_base_url.strip()
            if not url or any(char.isspace() for char in url):
                raise ValueError("Invalid Langfuse base URL")
            parsed = urlsplit(url)
            if parsed.username is not None or parsed.password is not None:
                raise ValueError("Langfuse base URL must not contain credentials")
            if parsed.query or parsed.fragment:
                raise ValueError("Langfuse base URL must not contain query or fragment")
            if parsed.scheme not in {"http", "https"} or not parsed.hostname:
                raise ValueError("Invalid Langfuse base URL")
            try:
                port = parsed.port
            except ValueError:
                raise ValueError("Invalid Langfuse base URL") from None
            if port is not None and not (1 <= port <= 65535):
                raise ValueError("Invalid Langfuse base URL")
            if parsed.scheme == "http" and parsed.hostname not in {"127.0.0.1", "localhost", "::1"}:
                raise ValueError("Langfuse base URL must use HTTPS except loopback")
            self.langfuse_base_url = url.rstrip("/")
        for field_name in ("langfuse_project_id", "langfuse_secret_key"):
            value = getattr(self, field_name)
            raw = value.get_secret_value() if isinstance(value, SecretStr) else value
            if raw is None:
                continue
            if not isinstance(raw, str):
                raise ValueError("Invalid Langfuse key")
            stripped = raw.strip()
            if not stripped:
                setattr(self, field_name, None)
                continue
            if (
                len(stripped) > 512
                or not raw.isascii()
                or any(ord(char) < 32 or ord(char) == 127 for char in raw)
            ):
                raise ValueError("Invalid Langfuse key")
            if field_name == "langfuse_secret_key":
                setattr(self, field_name, SecretStr(stripped))
            else:
                setattr(self, field_name, stripped)
        return self

    def live_api_key_text(self) -> str | None:
        if self.live_model_api_key is None:
            return None
        value = self.live_model_api_key.get_secret_value()
        return value if value.strip() else None

    def langfuse_secret_text(self) -> str | None:
        if self.langfuse_secret_key is None:
            return None
        value = self.langfuse_secret_key.get_secret_value()
        return value if value.strip() else None

    @property
    def langfuse_configured(self) -> bool:
        return bool(
            self.langfuse_base_url and self.langfuse_project_id and self.langfuse_secret_text()
        )

    @property
    def live_model_configured(self) -> bool:
        return bool(self.live_model_base_url and self.live_model_id and self.live_api_key_text())

    @property
    def live_cost_policy_configured(self) -> bool:
        return (
            self.live_model_input_cost_per_mtok is not None
            and self.live_model_output_cost_per_mtok is not None
            and self.live_model_chat_overhead_tokens is not None
        )

    @property
    def live_cost_ceiling_configured(self) -> bool:
        return (
            self.live_model_max_cost_usd is not None
            and self.live_model_configured
            and self.live_cost_policy_configured
        )
