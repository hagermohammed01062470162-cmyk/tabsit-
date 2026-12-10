"""BM25 lexical scoring for exact Arabic terms.

Dense multilingual embeddings blur rare terms (names, formulas, numbers).
BM25 catches them. Raw BM25 scores are unbounded, so they are divided by the
maximum score the query could theoretically reach (``idf * (k1 + 1)`` per
distinct query term). That puts the lexical signal in [0, 1] and makes it
comparable across queries, which is what the fusion and the refusal threshold
need.
"""

from __future__ import annotations

import math
from collections import Counter
from typing import Sequence

import numpy as np


class Bm25Index:
    """Okapi BM25 over a fixed corpus of tokenized documents."""

    def __init__(self, documents: Sequence[Sequence[str]], *, k1: float = 1.5, b: float = 0.75):
        if k1 <= 0:
            raise ValueError("k1 must be positive")
        if not 0 <= b <= 1:
            raise ValueError("b must be between 0 and 1")
        self.k1 = k1
        self.b = b
        self._term_frequencies = [Counter(document) for document in documents]
        self._lengths = np.array([len(document) for document in documents], dtype=np.float64)
        self._size = len(documents)
        self._average_length = float(self._lengths.mean()) if self._size else 0.0
        document_frequency: Counter[str] = Counter()
        for frequencies in self._term_frequencies:
            document_frequency.update(frequencies.keys())
        self._idf = {
            term: math.log(1 + (self._size - frequency + 0.5) / (frequency + 0.5))
            for term, frequency in document_frequency.items()
        }

    def __len__(self) -> int:
        return self._size

    def idf(self, term: str) -> float:
        """Inverse document frequency; unseen terms get the maximum value."""
        if term in self._idf:
            return self._idf[term]
        return math.log(1 + (self._size + 0.5) / 0.5) if self._size else 0.0

    def normalized_scores(self, query_terms: Sequence[str]) -> np.ndarray:
        """BM25 scores divided by the query's theoretical maximum, in [0, 1]."""
        if self._size == 0:
            return np.zeros(0, dtype=np.float32)
        terms = list(dict.fromkeys(query_terms))
        if not terms:
            return np.zeros(self._size, dtype=np.float32)

        scores = np.zeros(self._size, dtype=np.float64)
        for term in terms:
            idf = self.idf(term)
            if idf <= 0:
                continue
            for row, frequencies in enumerate(self._term_frequencies):
                frequency = frequencies.get(term, 0)
                if not frequency:
                    continue
                length = self._lengths[row]
                denominator = frequency + self.k1 * (
                    1
                    - self.b
                    + self.b * (length / self._average_length if self._average_length else 1)
                )
                scores[row] += idf * (frequency * (self.k1 + 1)) / denominator

        maximum = sum(self.idf(term) * (self.k1 + 1) for term in terms)
        if maximum <= 0:
            return np.zeros(self._size, dtype=np.float32)
        return np.clip(scores / maximum, 0.0, 1.0).astype(np.float32)
