import hashlib
import math
import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from scout.corpus.text import normalize_text

LOCAL_HASH_MODEL_ID = "local-hash-v1"
MODEL_NORMALIZATION_ID = "scout-lower-v1"
SUPPORTED_EMBEDDING_MODELS = frozenset({LOCAL_HASH_MODEL_ID})
MIN_EMBEDDING_DIMENSION = 8
MAX_EMBEDDING_DIMENSION = 2048
DEFAULT_EMBEDDING_DIMENSION = 384
TOKEN_RE = re.compile(r"\w+", re.UNICODE)


class EmbeddingError(ValueError):
    pass


class EmbeddingModel(Protocol):
    @property
    def model_id(self) -> str: ...

    @property
    def dimension(self) -> int: ...

    def embed(self, texts: Sequence[str]) -> list[list[float]]: ...


def model_normalize(text: str) -> str:
    return normalize_text(text).lower()


def _feature_hash(feature: str) -> int:
    return int.from_bytes(hashlib.sha256(feature.encode("utf-8")).digest()[:9], "big")


def _l2_normalize(values: list[float]) -> list[float]:
    norm = math.sqrt(sum(value * value for value in values))
    if norm == 0.0:
        return values
    return [value / norm for value in values]


@dataclass(frozen=True, slots=True)
class LocalHashEmbeddingModel:
    dimension: int = DEFAULT_EMBEDDING_DIMENSION
    model_id: str = LOCAL_HASH_MODEL_ID

    def __post_init__(self) -> None:
        if (
            not isinstance(self.dimension, int)
            or isinstance(self.dimension, bool)
            or not MIN_EMBEDDING_DIMENSION <= self.dimension <= MAX_EMBEDDING_DIMENSION
        ):
            raise EmbeddingError("Unsupported embedding dimension")

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        return [self.embed_one(text) for text in texts]

    def embed_one(self, text: str) -> list[float]:
        model_text = model_normalize(text)
        if not model_text.strip():
            return [0.0] * self.dimension
        vector = [0.0] * self.dimension
        tokens = TOKEN_RE.findall(model_text)
        if tokens:
            token_counts = Counter(tokens)
            for token, count in token_counts.items():
                self._add_feature(vector, f"w:{token}", 1.0 * count)
            for token, count in token_counts.items():
                padded = f"#{token}#"
                if len(padded) < 3:
                    continue
                trigram_counts: Counter[str] = Counter(
                    padded[index : index + 3] for index in range(len(padded) - 2)
                )
                for trigram, trigram_count in trigram_counts.items():
                    self._add_feature(vector, f"g:{trigram}", 0.5 * trigram_count * count)
        else:
            char_counts = Counter(char for char in model_text if not char.isspace())
            for char, count in char_counts.items():
                self._add_feature(vector, f"c:{char}", 1.0 * count)
        normalized = _l2_normalize(vector)
        if all(value == 0.0 for value in normalized):
            digest = hashlib.sha256(b"fallback:" + model_text.encode("utf-8")).digest()
            index = int.from_bytes(digest[:8], "big") % self.dimension
            normalized[index] = 1.0
            normalized = _l2_normalize(normalized)
        if not all(math.isfinite(value) for value in normalized):
            raise EmbeddingError("Embedding model produced non-finite values")
        return normalized

    def _add_feature(self, vector: list[float], feature: str, weight: float) -> None:
        digest = hashlib.sha256(feature.encode("utf-8")).digest()
        index = int.from_bytes(digest[:8], "big") % self.dimension
        sign = 1.0 if (digest[8] & 1) == 0 else -1.0
        vector[index] += sign * weight


def embedding_model_for(model_id: str, dimension: int) -> EmbeddingModel:
    if model_id not in SUPPORTED_EMBEDDING_MODELS:
        raise EmbeddingError("Unsupported embedding model")
    if model_id == LOCAL_HASH_MODEL_ID:
        return LocalHashEmbeddingModel(dimension=dimension)
    raise EmbeddingError("Unsupported embedding model")


__all__ = [
    "DEFAULT_EMBEDDING_DIMENSION",
    "EmbeddingError",
    "EmbeddingModel",
    "LOCAL_HASH_MODEL_ID",
    "LocalHashEmbeddingModel",
    "MAX_EMBEDDING_DIMENSION",
    "MIN_EMBEDDING_DIMENSION",
    "MODEL_NORMALIZATION_ID",
    "SUPPORTED_EMBEDDING_MODELS",
    "embedding_model_for",
    "model_normalize",
]
