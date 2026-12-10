"""Hybrid retrieval: dense cosine + BM25, fused, then diversified with MMR.

Fusion is a weighted sum of two scores that are both bounded in [0, 1]
(cosine, and BM25 divided by its theoretical maximum), so the fused score is
also bounded and can be compared against a refusal threshold that was measured
once, not tuned per query.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

import numpy as np

from app.core.arabic import normalize_arabic, tokenize
from app.core.embeddings import Embedder
from app.core.index import SubjectIndex
from app.settings import Settings


@dataclass(frozen=True)
class RetrievedPassage:
    """A retrieved chunk with the scores that ranked it."""

    chunk_id: str
    material: str
    page: int
    heading: str | None
    text: str
    dense_score: float
    lexical_score: float
    score: float
    #: What extraction made of this passage's page: ok, repaired or suspect.
    text_quality: str = "ok"
    #: What the material calls ``page``: page, slide, sheet, table or file.
    page_kind: str = "page"


@dataclass(frozen=True)
class RetrievalResult:
    """Passages handed to the model, plus the best fused score."""

    passages: tuple[RetrievedPassage, ...]
    best_score: float

    @property
    def is_empty(self) -> bool:
        return not self.passages


class Retriever:
    """Retrieves passages from a single subject index."""

    def __init__(self, embedder: Embedder, settings: Settings) -> None:
        self._embedder = embedder
        self._settings = settings

    def retrieve(
        self, index: SubjectIndex, question: str, top_k: int | None = None
    ) -> RetrievalResult:
        """Return the best diverse passages for ``question``."""
        settings = self._settings
        limit = top_k or settings.retrieval_top_k
        if limit <= 0:
            raise ValueError("top_k must be positive")
        if len(index) == 0:
            return RetrievalResult(passages=(), best_score=0.0)

        query_vector = self._embedder.embed_query(question)
        dense = np.clip(index.matrix @ query_vector, 0.0, 1.0).astype(np.float32)

        query_terms = tokenize(
            normalize_arabic(
                question,
                fold_hamza=settings.normalize_hamza,
                fold_taa_marbuta=settings.normalize_taa_marbuta,
            )
        )
        lexical = index.bm25.normalized_scores(query_terms)

        fused = settings.dense_weight * dense + settings.lexical_weight * lexical
        best_score = float(fused.max())

        candidate_count = min(len(index), max(settings.retrieval_candidates, limit))
        candidate_rows = np.argsort(-fused)[:candidate_count]
        selected = _mmr(
            index.matrix,
            fused,
            candidate_rows,
            limit,
            settings.mmr_lambda,
        )

        passages = tuple(
            RetrievedPassage(
                chunk_id=index.chunks[row].chunk_id,
                material=index.chunks[row].material,
                page=index.chunks[row].page,
                heading=index.chunks[row].heading,
                text=index.chunks[row].text,
                dense_score=float(dense[row]),
                lexical_score=float(lexical[row]),
                score=float(fused[row]),
                text_quality=index.chunks[row].text_quality,
                page_kind=index.chunks[row].page_kind,
            )
            for row in selected
        )
        return RetrievalResult(passages=passages, best_score=best_score)


def _mmr(
    matrix: np.ndarray,
    scores: np.ndarray,
    candidates: Sequence[int],
    limit: int,
    lam: float,
) -> list[int]:
    """Maximal marginal relevance over the candidate rows."""
    remaining = [int(row) for row in candidates]
    selected: list[int] = []
    while remaining and len(selected) < limit:
        if not selected:
            best = max(remaining, key=lambda row: scores[row])
        else:
            selected_vectors = matrix[selected]

            def value(row: int) -> float:
                redundancy = float(np.max(matrix[row] @ selected_vectors.T))
                return lam * float(scores[row]) - (1 - lam) * redundancy

            best = max(remaining, key=value)
        selected.append(best)
        remaining.remove(best)
    return selected
