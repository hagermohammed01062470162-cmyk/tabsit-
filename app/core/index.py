"""In-memory retrieval index for one subject, plus a small versioned cache.

Vectors live in SQLite as float32 blobs. On first use after a change they are
loaded into a single numpy matrix per subject, so a query is one matrix
multiply. The cache is keyed by the subject's version counter, which every
write bumps, so a cached index can never serve stale chunks.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import Callable, Sequence

import numpy as np

from app.core.lexical import Bm25Index


@dataclass(frozen=True)
class ChunkRecord:
    """One chunk as stored in the database."""

    chunk_id: str
    material: str
    page: int
    heading: str | None
    text: str
    tokens: tuple[str, ...]
    vector: np.ndarray
    material_id: str = ""
    #: "ok", "repaired" or "suspect", from the page this chunk came from.
    text_quality: str = "ok"
    #: What the material calls ``page``: page, slide, sheet, table or file.
    page_kind: str = "page"


@dataclass(frozen=True)
class SubjectIndex:
    """Everything retrieval needs for one subject."""

    subject_id: str
    chunks: tuple[ChunkRecord, ...]
    matrix: np.ndarray
    bm25: Bm25Index

    def __len__(self) -> int:
        return len(self.chunks)


def build_index(
    subject_id: str, records: Sequence[ChunkRecord], *, k1: float, b: float
) -> SubjectIndex:
    """Assemble a :class:`SubjectIndex` from stored chunk records."""
    if not records:
        raise ValueError("cannot build an index without chunks")
    matrix = np.vstack([record.vector for record in records]).astype(np.float32)
    bm25 = Bm25Index([list(record.tokens) for record in records], k1=k1, b=b)
    return SubjectIndex(subject_id=subject_id, chunks=tuple(records), matrix=matrix, bm25=bm25)


class IndexCache:
    """Process-wide, thread-safe cache of subject indexes."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._items: dict[str, tuple[int, SubjectIndex]] = {}

    def get_or_build(
        self,
        subject_id: str,
        version: int,
        builder: Callable[[], SubjectIndex | None],
    ) -> SubjectIndex | None:
        with self._lock:
            cached = self._items.get(subject_id)
            if cached is not None and cached[0] == version:
                return cached[1]
        index = builder()
        with self._lock:
            if index is None:
                self._items.pop(subject_id, None)
            else:
                self._items[subject_id] = (version, index)
        return index

    def invalidate(self, subject_id: str) -> None:
        with self._lock:
            self._items.pop(subject_id, None)

    def clear(self) -> None:
        with self._lock:
            self._items.clear()
