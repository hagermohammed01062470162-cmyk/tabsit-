"""Text embedding backends.

Two implementations share one protocol:

* :class:`SentenceTransformerEmbedder` loads a local multilingual model
  (default ``intfloat/multilingual-e5-base``) and applies the ``query:`` /
  ``passage:`` prefixes its model card requires. The model is loaded once per
  process and cached.
* :class:`HashingEmbedder` is a deterministic, dependency-free feature-hashing
  embedder used by the test suite and by offline smoke runs. It needs no
  download and no network.

Vectors are always L2-normalized, so cosine similarity is a dot product.
"""

from __future__ import annotations

import hashlib
import threading
from typing import Protocol, Sequence

import numpy as np

from app.core.arabic import normalize_arabic, tokenize
from app.core.errors import EmbeddingModelMissingError
from app.settings import Settings

_MODEL_CACHE: dict[tuple[str, str], object] = {}
_MODEL_LOCK = threading.Lock()


class Embedder(Protocol):
    """Minimal embedding interface used by ingestion and retrieval."""

    name: str

    @property
    def dim(self) -> int: ...

    def embed_passages(self, texts: Sequence[str]) -> np.ndarray: ...

    def embed_query(self, text: str) -> np.ndarray: ...


def _l2_normalize(matrix: np.ndarray) -> np.ndarray:
    norms = np.linalg.norm(matrix, axis=-1, keepdims=True)
    norms[norms == 0] = 1.0
    return matrix / norms


class SentenceTransformerEmbedder:
    """Local multilingual sentence-transformers model."""

    name = "sentence-transformers"

    def __init__(
        self,
        model_name: str = "intfloat/multilingual-e5-base",
        *,
        device: str = "cpu",
        query_prefix: str = "query: ",
        passage_prefix: str = "passage: ",
        batch_size: int = 16,
    ) -> None:
        self.model_name = model_name
        self.device = device
        self.query_prefix = query_prefix
        self.passage_prefix = passage_prefix
        self.batch_size = batch_size
        self._model = None
        self._dim: int | None = None

    def _load(self):
        if self._model is None:
            with _MODEL_LOCK:
                if self._model is None:
                    key = (self.model_name, self.device)
                    model = _MODEL_CACHE.get(key)
                    if model is None:
                        model = self._build()
                        _MODEL_CACHE[key] = model
                    self._model = model
                    self._dim = int(model.get_sentence_embedding_dimension())
        return self._model

    def _build(self):
        """Load the model, or say what to do when it is not on this machine.

        The import is lazy so tests and offline runs never need torch. Every way
        this can fail (no package, no model on disk, no internet to fetch it)
        means the same thing to the student, so they share one message.
        """
        try:
            # Imported lazily so tests and offline runs never need torch.
            from sentence_transformers import SentenceTransformer

            return SentenceTransformer(self.model_name, device=self.device)
        except Exception as exc:  # noqa: BLE001 - every failure here has one fix
            raise EmbeddingModelMissingError() from exc

    @property
    def dim(self) -> int:
        if self._dim is None:
            self._load()
        assert self._dim is not None
        return self._dim

    def _encode(self, texts: Sequence[str]) -> np.ndarray:
        if not texts:
            return np.zeros((0, self.dim), dtype=np.float32)
        model = self._load()
        vectors = model.encode(
            list(texts),
            batch_size=self.batch_size,
            convert_to_numpy=True,
            normalize_embeddings=True,
            show_progress_bar=False,
        )
        return np.asarray(vectors, dtype=np.float32)

    def embed_passages(self, texts: Sequence[str]) -> np.ndarray:
        return self._encode([f"{self.passage_prefix}{text}" for text in texts])

    def embed_query(self, text: str) -> np.ndarray:
        return self._encode([f"{self.query_prefix}{text}"])[0]


class HashingEmbedder:
    """Deterministic feature-hashing embedder (no model, no network)."""

    name = "hash"

    def __init__(self, dim: int = 512) -> None:
        if dim <= 0:
            raise ValueError("dim must be positive")
        self._dim = dim

    @property
    def dim(self) -> int:
        return self._dim

    def _features(self, text: str) -> list[str]:
        tokens = tokenize(normalize_arabic(text))
        features = list(tokens)
        features.extend(f"{a}_{b}" for a, b in zip(tokens, tokens[1:]))
        return features

    def _vector(self, text: str) -> np.ndarray:
        vector = np.zeros(self._dim, dtype=np.float32)
        for feature in self._features(text):
            digest = hashlib.blake2b(feature.encode("utf-8"), digest_size=8).digest()
            value = int.from_bytes(digest, "big")
            bucket = value % self._dim
            sign = 1.0 if (value >> 63) & 1 else -1.0
            vector[bucket] += sign
        return vector

    def embed_passages(self, texts: Sequence[str]) -> np.ndarray:
        if not texts:
            return np.zeros((0, self._dim), dtype=np.float32)
        return _l2_normalize(np.vstack([self._vector(text) for text in texts]))

    def embed_query(self, text: str) -> np.ndarray:
        return _l2_normalize(self._vector(text)[None, :])[0]


def build_embedder(settings: Settings) -> Embedder:
    """Construct the embedder named by the configuration."""
    if settings.embedder == "hash":
        return HashingEmbedder()
    return SentenceTransformerEmbedder(
        model_name=settings.embedding_model,
        device=settings.embedding_device,
        query_prefix=settings.embedding_query_prefix,
        passage_prefix=settings.embedding_passage_prefix,
        batch_size=settings.embedding_batch_size,
    )
