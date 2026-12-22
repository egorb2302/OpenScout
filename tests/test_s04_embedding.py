from collections.abc import Sequence

from scout.embedding import LocalHashEmbeddingModel
from scout.vector import cosine_similarity


def test_cosine_similarity_three_vectors_zero_and_order() -> None:
    a = [1.0, 0.0, 0.0]
    b = [0.9, 0.1, 0.0]
    c = [0.0, 1.0, 0.0]
    zero = [0.0, 0.0, 0.0]
    scores = [cosine_similarity(a, vector) for vector in (a, b, c)]
    assert scores[0] == 1.0
    assert 0.99 < scores[1] < 1.0
    assert scores[2] == 0.0
    assert cosine_similarity(a, zero) is None
    assert cosine_similarity(zero, zero) is None
    assert (
        sorted(
            [("a", [1.0, 0.0, 0.0]), ("b", b), ("c", c), ("z", zero)],
            key=lambda item: -1.0 if (score := cosine_similarity(a, item[1])) is None else -score,
        )[0][0]
        == "a"
    )


def test_embedding_protocol_and_dimension_change() -> None:
    class CountingModel:
        model_id = "local-hash-v1"

        def __init__(self, dimension: int) -> None:
            self.dimension = dimension
            self.calls = 0

        def embed(self, texts: Sequence[str]) -> list[list[float]]:
            self.calls += 1
            return LocalHashEmbeddingModel(self.dimension).embed(texts)

    model = CountingModel(16)
    vectors = model.embed(["alpha", "beta"])
    assert model.calls == 1
    assert len(vectors) == 2 and all(len(vector) == 16 for vector in vectors)
    assert len(LocalHashEmbeddingModel(8).embed_one("alpha")) == 8
