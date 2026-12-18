"""Real semantic embeddings backed by sentence-transformers, alongside the hashing baseline.

The model is loaded lazily so importing the package or using the deterministic baseline never downloads
anything. Install the optional dependency (``pip install sentence-transformers``) or inject an already loaded
model/callable to use a real semantic encoder.
"""
from __future__ import annotations

import numpy as np

DEFAULT_MODEL = "sentence-transformers/all-MiniLM-L6-v2"


class MissingSemanticDependency(RuntimeError):
    """Raised when the semantic embedder is selected but sentence-transformers is not installed."""


class SentenceTransformerEmbedder:
    """Sentence-transformers encoder returning L2-normalised float32 vectors."""

    def __init__(self, model_name: str = DEFAULT_MODEL, model=None, device: str | None = None):
        self.model_name = model_name
        self.device = device
        self._model = model
        self._dim: int | None = None

    def _load(self):
        if self._model is None:
            try:
                from sentence_transformers import SentenceTransformer
            except ImportError as exc:  # pragma: no cover - depends on optional install
                raise MissingSemanticDependency(
                    "sentence-transformers is not installed; install the optional retrieval dependency"
                ) from exc
            self._model = SentenceTransformer(self.model_name, device=self.device)
        return self._model

    def _encode(self, texts: list[str]) -> np.ndarray:
        model = self._load()
        try:
            arr = model.encode(texts, normalize_embeddings=True, show_progress_bar=False)
        except TypeError:
            # Minimal injected models in tests may accept only positional text.
            arr = model.encode(texts)
        arr = np.asarray(arr, dtype=np.float32)
        if arr.ndim == 1:
            arr = arr.reshape(1, -1)
        norms = np.linalg.norm(arr, axis=1, keepdims=True)
        norms[norms == 0.0] = 1.0
        return arr / norms

    @property
    def dim(self) -> int:
        if self._dim is None:
            model = self._load()
            getter = getattr(model, "get_sentence_embedding_dimension", None)
            if callable(getter):
                self._dim = int(getter())
            else:
                self._dim = int(self._encode(["dimension probe"]).shape[1])
        return self._dim

    def embed(self, text: str) -> np.ndarray:
        return self._encode([str(text)])[0]

    def embed_many(self, texts: list[str]) -> np.ndarray:
        if not texts:
            return np.zeros((0, self.dim), dtype=np.float32)
        return self._encode([str(t) for t in texts])


SemanticEmbedder = SentenceTransformerEmbedder

__all__ = ["DEFAULT_MODEL", "MissingSemanticDependency", "SemanticEmbedder", "SentenceTransformerEmbedder"]
