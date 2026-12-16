"""Snapshot retrieval and reciprocal rank fusion (spec section 7.2).

Two channels (lexical BM25 and a deterministic bag-of-tokens embedding
cosine), merged by reciprocal rank fusion. The full rank trace is retained,
mechanism families are deduplicated, and cross-domain hits get up to five
reserved places among at most twenty-five candidates.
"""

from __future__ import annotations

import math
import re
import uuid
from collections import Counter
from dataclasses import dataclass, replace
from typing import Protocol

from pydantic import BaseModel, Field

from app.domain.types import Snapshot

STOPWORDS = frozenset(
    {
        "a", "an", "and", "are", "as", "at", "be", "by", "for", "from", "in", "is", "it",
        "of", "on", "or", "that", "the", "to", "with", "we", "this", "these", "those",
    }
)


def tokenize(text: str) -> tuple[str, ...]:
    return tuple(t for t in re.findall(r"[a-z0-9]+", text.lower()) if t not in STOPWORDS)


@dataclass(frozen=True)
class SnapshotDoc:
    record_id: uuid.UUID
    text: str
    mechanism_family: str
    domain: str
    claim_ids: tuple[uuid.UUID, ...] = ()
    evidence_ids: tuple[uuid.UUID, ...] = ()
    kind: str = "claim"

    @property
    def doc_id(self) -> str:
        return str(self.record_id)


@dataclass(frozen=True)
class RetrievalQuery:
    text: str
    domain: str
    mechanism_family: str | None = None


@dataclass(frozen=True)
class RetrievalHit:
    doc_id: str
    score: float
    rank: int


class Retriever(Protocol):
    channel: str

    def retrieve(
        self, query: RetrievalQuery, docs: tuple[SnapshotDoc, ...], limit: int
    ) -> tuple[RetrievalHit, ...]: ...


class LexicalRetriever:
    """Okapi BM25 over the snapshot's tokenised text."""

    channel = "lexical"
    k1 = 1.2
    b = 0.75

    def retrieve(
        self, query: RetrievalQuery, docs: tuple[SnapshotDoc, ...], limit: int
    ) -> tuple[RetrievalHit, ...]:
        if not docs or limit <= 0:
            return ()
        terms = tokenize(query.text)
        q_terms = tuple(dict.fromkeys(terms))
        if not q_terms:
            return ()
        tokenized = {doc.doc_id: tokenize(doc.text) for doc in docs}
        n = len(tokenized)
        avg_len = sum(len(toks) for toks in tokenized.values()) / n
        if avg_len == 0:
            ordered = sorted(tokenized)
            return tuple(
                RetrievalHit(doc_id=doc_id, score=0.0, rank=rank)
                for rank, doc_id in enumerate(ordered[:limit], start=1)
            )
        df: Counter[str] = Counter()
        for toks in tokenized.values():
            for term in set(toks):
                df[term] += 1
        scored: list[tuple[float, str]] = []
        for doc_id, toks in tokenized.items():
            tf = Counter(toks)
            length = len(toks)
            score = 0.0
            for term in q_terms:
                if term not in tf:
                    continue
                idf = math.log(1 + (n - df[term] + 0.5) / (df[term] + 0.5))
                denom = tf[term] + self.k1 * (1 - self.b + self.b * length / avg_len)
                score += idf * tf[term] * (self.k1 + 1) / denom
            scored.append((score, doc_id))
        scored.sort(key=lambda pair: (-pair[0], pair[1]))
        return tuple(
            RetrievalHit(doc_id=doc_id, score=score, rank=rank)
            for rank, (score, doc_id) in enumerate(scored[:limit], start=1)
        )


class EmbeddingRetriever:
    """Deterministic bag-of-tokens cosine; no external model in this slice."""

    channel = "embedding"

    @staticmethod
    def _vector(tokens: tuple[str, ...]) -> Counter[str]:
        return Counter(tokens)

    @staticmethod
    def _cosine(a: Counter[str], b: Counter[str]) -> float:
        dot = sum(count * b.get(term, 0) for term, count in a.items())
        norm_a = math.sqrt(sum(count * count for count in a.values()))
        norm_b = math.sqrt(sum(count * count for count in b.values()))
        if norm_a == 0 or norm_b == 0:
            return 0.0
        return dot / (norm_a * norm_b)

    def retrieve(
        self, query: RetrievalQuery, docs: tuple[SnapshotDoc, ...], limit: int
    ) -> tuple[RetrievalHit, ...]:
        if not docs or limit <= 0:
            return ()
        query_vec = self._vector(tokenize(query.text))
        scored = [
            (self._cosine(query_vec, self._vector(tokenize(doc.text))), doc.doc_id)
            for doc in docs
        ]
        scored.sort(key=lambda pair: (-pair[0], pair[1]))
        return tuple(
            RetrievalHit(doc_id=doc_id, score=score, rank=rank)
            for rank, (score, doc_id) in enumerate(scored[:limit], start=1)
        )


DEFAULT_RETRIEVERS: tuple[Retriever, ...] = (LexicalRetriever(), EmbeddingRetriever())


class RetrievalSettings(BaseModel):
    model_config = {"frozen": True}

    hits_per_channel: int = Field(default=20, ge=1)
    rrf_k: int = Field(default=60, ge=1)
    max_candidates: int = Field(default=25, ge=1)
    max_cross_domain: int = Field(default=5, ge=0)


@dataclass(frozen=True)
class RankTrace:
    doc_id: str
    ranks: dict[str, int]
    rrf_score: float
    selected: bool = False
    exclusion: str | None = None


@dataclass(frozen=True)
class RetrievalResult:
    selected: tuple[SnapshotDoc, ...]
    trace: tuple[RankTrace, ...]
    settings: RetrievalSettings


def permitted_docs(
    snapshot: Snapshot, docs: tuple[SnapshotDoc, ...]
) -> tuple[SnapshotDoc, ...]:
    """Keep only documents permitted by the snapshot's record IDs."""
    permitted = set(snapshot.permitted_record_ids)
    return tuple(doc for doc in docs if doc.record_id in permitted)


def fuse(
    query: RetrievalQuery,
    docs: tuple[SnapshotDoc, ...],
    retrievers: tuple[Retriever, ...] = DEFAULT_RETRIEVERS,
    settings: RetrievalSettings | None = None,
) -> RetrievalResult:
    settings = settings or RetrievalSettings()
    by_id = {doc.doc_id: doc for doc in docs}
    ranks: dict[str, dict[str, int]] = {}
    for retriever in retrievers:
        for hit in retriever.retrieve(query, docs, settings.hits_per_channel):
            ranks.setdefault(hit.doc_id, {})[retriever.channel] = hit.rank
    fused = sorted(
        (
            (sum(1 / (settings.rrf_k + rank) for rank in channel_ranks.values()), doc_id)
            for doc_id, channel_ranks in ranks.items()
        ),
        key=lambda pair: (-pair[0], pair[1]),
    )
    trace: dict[str, RankTrace] = {
        doc_id: RankTrace(doc_id=doc_id, ranks=dict(ranks[doc_id]), rrf_score=score)
        for score, doc_id in fused
    }

    family_seen: set[str] = set()
    eligible: list[str] = []
    for _, doc_id in fused:
        doc = by_id[doc_id]
        if doc.mechanism_family in family_seen:
            trace[doc_id] = replace(trace[doc_id], exclusion="mechanism_family_duplicate")
            continue
        family_seen.add(doc.mechanism_family)
        eligible.append(doc_id)

    selected: set[str] = set()
    cross_selected = 0
    for doc_id in eligible:
        if len(selected) >= settings.max_candidates:
            break
        doc = by_id[doc_id]
        if doc.domain != query.domain and cross_selected < settings.max_cross_domain:
            selected.add(doc_id)
            cross_selected += 1

    for doc_id in eligible:
        if doc_id in selected:
            continue
        doc = by_id[doc_id]
        if doc.domain != query.domain:
            trace[doc_id] = replace(trace[doc_id], exclusion="cross_domain_cap")
        elif len(selected) < settings.max_candidates:
            selected.add(doc_id)
        else:
            trace[doc_id] = replace(trace[doc_id], exclusion="capacity")

    ordered = [doc_id for doc_id in eligible if doc_id in selected]
    for doc_id in ordered:
        trace[doc_id] = replace(trace[doc_id], selected=True)
    return RetrievalResult(
        selected=tuple(by_id[doc_id] for doc_id in ordered),
        trace=tuple(trace[doc_id] for _, doc_id in fused),
        settings=settings,
    )
