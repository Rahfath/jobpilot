"""First-pass similarity on CPU: an ONNX model with no PyTorch, fine on 4 GB machines.

An "embedding" turns text into a list of numbers (a vector). Texts with similar
meaning get vectors that point in similar directions, so we can compare a job
and a CV by measuring the angle between their vectors.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

import numpy as np
from fastembed import TextEmbedding
from numpy.typing import NDArray

FloatMatrix = NDArray[np.float32]  # one row per text, one column per number in the vector


class Embedder:
    """Computes unit-length embeddings in small batches."""

    def __init__(self, model_name: str, cache_dir: Path, threads: int) -> None:
        self.model_name = model_name
        cache_dir.mkdir(parents=True, exist_ok=True)
        # The model is downloaded once into cache_dir, then loaded from disk.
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
            list(self._model.embed(list(texts), batch_size=16)),  # 16 texts at a time saves memory
            dtype=np.float32,
        )
        # Scale every vector to length 1, so a dot product becomes a cosine similarity.
        # The clip avoids dividing by zero.
        norms = np.linalg.norm(vectors, axis=1, keepdims=True).clip(min=1e-12)
        return np.asarray(vectors / norms, dtype=np.float32)


def best_resume(
    job_vectors: FloatMatrix,
    resume_vectors: FloatMatrix,
) -> tuple[NDArray[np.intp], NDArray[np.float32]]:
    """For each job: the index of the closest CV variant and its cosine similarity."""
    similarity = job_vectors @ resume_vectors.T  # unit vectors, so dot product is cosine
    return similarity.argmax(axis=1), similarity.max(axis=1)  # best CV index, best score
