"""Okapi BM25 (no external dependency)."""
from __future__ import annotations

import math
from collections import Counter


class BM25:
    def __init__(self, docs: list[list[str]], k1: float = 1.5, b: float = 0.75):
        self.k1, self.b = k1, b
        self.n = len(docs)
        self.tf = [Counter(d) for d in docs]
        self.dl = [len(d) for d in docs]
        self.avgdl = (sum(self.dl) / self.n) if self.n else 1.0
        self.df: Counter = Counter()
        for c in self.tf:
            self.df.update(c.keys())

    def idf(self, term: str) -> float:
        n = self.df.get(term, 0)
        return math.log((self.n - n + 0.5) / (n + 0.5) + 1.0)

    def scores(self, query: list[str]) -> list[float]:
        out = []
        for i in range(self.n):
            s, tf, dl = 0.0, self.tf[i], self.dl[i]
            for t in set(query):
                f = tf.get(t, 0)
                if not f:
                    continue
                s += self.idf(t) * f * (self.k1 + 1) / (f + self.k1 * (1 - self.b + self.b * dl / (self.avgdl or 1)))
            out.append(s)
        return out


def normalized(scores: list[float]) -> list[float]:
    m = max(scores) if scores else 0.0
    return [s / m if m > 0 else 0.0 for s in scores]
