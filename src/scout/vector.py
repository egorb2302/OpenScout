import math
from collections.abc import Sequence
from typing import Any

from sqlalchemy.types import UserDefinedType


def vector_literal(values: Sequence[float]) -> str:
    parts: list[str] = []
    for value in values:
        number = float(value)
        if not math.isfinite(number):
            raise ValueError("Vector values must be finite")
        parts.append(repr(number))
    return "[" + ",".join(parts) + "]"


def parse_vector(value: str) -> list[float]:
    stripped = value.strip()
    if not stripped.startswith("[") or not stripped.endswith("]"):
        raise ValueError("Invalid vector literal")
    inner = stripped[1:-1].strip()
    if not inner:
        return []
    return [float(part) for part in inner.split(",")]


def cosine_similarity(left: Sequence[float], right: Sequence[float]) -> float | None:
    if len(left) != len(right):
        raise ValueError("Vectors must have the same dimension")
    dot = 0.0
    left_norm = 0.0
    right_norm = 0.0
    for a_raw, b_raw in zip(left, right, strict=True):
        a = float(a_raw)
        b = float(b_raw)
        if not math.isfinite(a) or not math.isfinite(b):
            raise ValueError("Vector values must be finite")
        dot += a * b
        left_norm += a * a
        right_norm += b * b
    if left_norm == 0.0 or right_norm == 0.0:
        return None
    return dot / (math.sqrt(left_norm) * math.sqrt(right_norm))


class Vector(UserDefinedType[list[float]]):
    cache_ok = True

    def get_col_spec(self, **kw: Any) -> str:
        return "vector"

    def bind_processor(self, dialect: Any) -> Any:
        def process(value: Any) -> Any:
            if value is None:
                return None
            if isinstance(value, str):
                return value
            return vector_literal(value)

        return process

    def result_processor(self, dialect: Any, coltype: Any) -> Any:
        def process(value: Any) -> Any:
            if value is None:
                return None
            if isinstance(value, str):
                return parse_vector(value)
            if isinstance(value, (list, tuple)):
                return [float(item) for item in value]
            return value

        return process


__all__ = ["Vector", "cosine_similarity", "parse_vector", "vector_literal"]
