from __future__ import annotations

import os
from collections.abc import Iterable
from importlib.metadata import version
from pathlib import Path
from typing import Protocol

import numpy as np

DEFAULT_EMBEDDING_MODEL = "BAAI/bge-small-en-v1.5"


class EmbeddingEncoder(Protocol):
    @property
    def key(self) -> str: ...

    def passages(
        self,
        texts: list[str],
    ) -> Iterable[np.ndarray]: ...

    def query(self, text: str) -> np.ndarray: ...


class LocalEmbeddingEncoder:
    """Local neural embedding inference through ONNX Runtime."""

    def __init__(self, cache: Path):
        from fastembed import TextEmbedding

        model = os.getenv(
            "APTIVI_SCREENING_MODEL",
            DEFAULT_EMBEDDING_MODEL,
        )
        self.key = f'fastembed:{version("fastembed")}:{model}:v1'
        self.model = TextEmbedding(
            model_name=model,
            cache_dir=str(cache),
            threads=1,
        )

    def passages(self, texts: list[str]) -> Iterable[np.ndarray]:
        return self.model.passage_embed(texts)

    def query(self, text: str) -> np.ndarray:
        return next(
            iter(
                self.model.query_embed(text),
            ),
        )


def _normalize_embedding(value) -> np.ndarray:
    result = np.asarray(value, dtype="<f4")

    if (
        result.ndim != 1
        or not result.size
        or not np.isfinite(result).all()
    ):
        raise ValueError("Invalid embedding")

    norm = float(np.linalg.norm(result))

    if not norm or not np.isfinite(norm):
        raise ValueError("Invalid embedding norm")

    return result / norm
