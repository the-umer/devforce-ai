"""Local embeddings, so that project memory needs no second API key."""

from __future__ import annotations

from functools import lru_cache
from typing import Protocol

from monitoring.logging import get_logger

log = get_logger("memory")
MODEL = "BAAI/bge-small-en-v1.5"
SIZE = 384


class Embedder(Protocol):
    def embed(self, texts: list[str]) -> list[list[float]]: ...


class LocalEmbedder:
    def __init__(self) -> None:
        from fastembed import TextEmbedding

        self._model = TextEmbedding(MODEL)

    def embed(self, texts: list[str]) -> list[list[float]]:
        return [vector.tolist() for vector in self._model.embed(texts)]


@lru_cache
def get_embedder() -> Embedder | None:
    """None if the model cannot be loaded; memory search then uses PostgreSQL text search."""
    try:
        return LocalEmbedder()
    except Exception as error:  # download, ONNX and import errors all mean the same thing here
        log.warning("embeddings_unavailable", error=str(error)[:300])
        return None
