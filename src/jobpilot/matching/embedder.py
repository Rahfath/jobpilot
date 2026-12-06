"""First-pass similarity on CPU: an ONNX model with no PyTorch, fine on 4 GB machines."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

import numpy as np
from fastembed import TextEmbedding
from numpy.typing import NDArray

FloatMatrix = NDArray[np.float32]


class Embedder:
    """Computes unit-length embeddings in small batches."""

    def __init__(self, model_name: str, cache_dir: Path, threads: int) -> None:
        self.model_name = model_name
        cache_dir.mkdir(parents=True, exist_ok=True)
        self._model = TextEmbedding(
            model_name=model_name,
            cache_dir=str(cache_dir),
            threads=threads,
        )

    def embed(self, texts: Sequence[str]) -> FloatMatrix:
        """One unit-length vector per text. The model truncates long texts itself."""
        if not texts:
            return np.empty((0, 0), dtype=np.float32)
        vectors = np.asarray(
            list(self._model.embed(list(texts), batch_size=16)),
            dtype=np.float32,
        )
        norms = np.linalg.norm(vectors, axis=1, keepdims=True).clip(min=1e-12)
        return np.asarray(vectors / norms, dtype=np.float32)


def best_resume(
    job_vectors: FloatMatrix,
    resume_vectors: FloatMatrix,
) -> tuple[NDArray[np.intp], NDArray[np.float32]]:
    """For each job: the index of the closest CV variant and its cosine similarity."""
    similarity = job_vectors @ resume_vectors.T  # unit vectors, so dot product is cosine
    return similarity.argmax(axis=1), similarity.max(axis=1)
