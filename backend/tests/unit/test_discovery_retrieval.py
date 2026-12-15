from __future__ import annotations

import uuid

from app.discovery.retrieval import (
    DEFAULT_RETRIEVERS,
    EmbeddingRetriever,
    LexicalRetriever,
    RetrievalQuery,
    RetrievalSettings,
    SnapshotDoc,
    fuse,
    permitted_docs,
)
from app.domain.types import Mode, Provenance, Snapshot

PROJECT = uuid.uuid4()


def _doc(
    text: str,
    family: str = "memory",
    domain: str = "agents",
    record_id: uuid.UUID | None = None,
) -> SnapshotDoc:
    return SnapshotDoc(
        record_id=record_id or uuid.uuid4(),
        text=text,
        mechanism_family=family,
        domain=domain,
    )


def _snapshot(*record_ids: uuid.UUID) -> Snapshot:
    return Snapshot(
        project_id=PROJECT,
        actor="fixture",
        provenance=Provenance(source="fixture"),
        mode=Mode.HISTORICAL_REPLAY,
        permitted_record_ids=record_ids,
        record_hashes={},
        cutoff=None,
        policy_version="v1",
        index_version="v1",
        manifest_digest="c" * 64,
    )


QUERY = RetrievalQuery(text="memory compression for long context", domain="agents")


def test_lexical_channel_ranks_token_overlap_desc() -> None:
    exact = _doc("memory compression reduces long context cost")
    partial = _doc("memory retrieval over a knowledge graph")
    unrelated = _doc("protein folding with diffusion")
    hits = LexicalRetriever().retrieve(QUERY, (unrelated, partial, exact), limit=3)
    assert hits[0].doc_id == str(exact.record_id)
    assert [h.rank for h in hits] == [1, 2, 3]


def test_embedding_channel_is_deterministic_bag_of_tokens_cosine() -> None:
    doc = _doc("memory compression memory")
    retriever = EmbeddingRetriever()
    first = retriever.retrieve(QUERY, (doc,), limit=1)
    second = EmbeddingRetriever().retrieve(QUERY, (doc,), limit=1)
    assert first == second
    identical = _doc(QUERY.text)
    score = EmbeddingRetriever().retrieve(QUERY, (identical,), limit=1)[0].score
    assert score == 1.0


def test_fusion_keeps_full_rank_trace_and_rrf_k() -> None:
    doc = _doc(QUERY.text)
    result = fuse(QUERY, (doc,), DEFAULT_RETRIEVERS)
    trace = result.trace[0]
    assert trace.ranks == {"lexical": 1, "embedding": 1}
    assert trace.rrf_score == 2 / 61
    assert trace.selected


def test_fusion_deduplicates_by_mechanism_family() -> None:
    first = _doc("memory compression for long context", family="memory")
    second = _doc("memory compression for long context again", family="memory")
    other = _doc("graph retrieval", family="graph")
    result = fuse(QUERY, (first, second, other), DEFAULT_RETRIEVERS)
    selected_ids = [d.record_id for d in result.selected]
    assert first.record_id in selected_ids
    assert second.record_id not in selected_ids
    dup_trace = next(t for t in result.trace if t.doc_id == str(second.record_id))
    assert dup_trace.exclusion == "mechanism_family_duplicate"


def test_fusion_reserves_cross_domain_slots_and_caps_total() -> None:
    in_domain = [_doc(f"memory compression variant {i}", family=f"fam-{i}") for i in range(30)]
    cross = [
        _doc(f"memory compression variant {i}", family=f"cross-{i}", domain="biology")
        for i in range(10)
    ]
    settings = RetrievalSettings(hits_per_channel=40)
    result = fuse(QUERY, (*in_domain, *cross), DEFAULT_RETRIEVERS, settings=settings)
    assert len(result.selected) == 25
    cross_selected = [d for d in result.selected if d.domain != QUERY.domain]
    assert len(cross_selected) == 5


def test_fusion_caps_total_when_few_cross_domain() -> None:
    docs = [_doc(f"memory compression variant {i}", family=f"fam-{i}") for i in range(40)]
    settings = RetrievalSettings(hits_per_channel=40)
    result = fuse(QUERY, docs, DEFAULT_RETRIEVERS, settings=settings)
    assert len(result.selected) == 25
    assert all(t.exclusion != "cross_domain_cap" for t in result.trace)
    assert sum(1 for t in result.trace if t.exclusion == "capacity") == 15


def test_settings_are_configurable() -> None:
    docs = [_doc(f"memory compression variant {i}", family=f"fam-{i}") for i in range(10)]
    settings = RetrievalSettings(hits_per_channel=40, rrf_k=10, max_candidates=3, max_cross_domain=1)
    result = fuse(QUERY, docs, DEFAULT_RETRIEVERS, settings=settings)
    assert len(result.selected) == 3
    top = result.trace[0]
    assert top.rrf_score == sum(1 / (10 + rank) for rank in top.ranks.values())
    narrow = fuse(QUERY, docs, DEFAULT_RETRIEVERS, settings=RetrievalSettings(hits_per_channel=2))
    assert all(rank <= 2 for t in narrow.trace for rank in t.ranks.values())
    assert len(narrow.trace) <= 4


def test_cross_domain_reservation_respects_max_candidates() -> None:
    cross = [
        _doc(f"memory compression cross {i}", family=f"cross-{i}", domain="biology")
        for i in range(6)
    ]
    local = [_doc(f"memory compression local {i}", family=f"local-{i}") for i in range(6)]
    settings = RetrievalSettings(hits_per_channel=40, max_candidates=3, max_cross_domain=5)
    result = fuse(QUERY, (*cross, *local), DEFAULT_RETRIEVERS, settings=settings)
    assert len(result.selected) == 3


def test_empty_token_corpus_does_not_crash() -> None:
    docs = (_doc("..."), _doc("!!!"))
    hits = LexicalRetriever().retrieve(QUERY, docs, limit=2)
    assert [h.rank for h in hits] == [1, 2]
    assert all(h.score == 0.0 for h in hits)


def test_default_settings_match_spec_7_2() -> None:
    settings = RetrievalSettings()
    assert settings.hits_per_channel == 20
    assert settings.rrf_k == 60
    assert settings.max_candidates == 25
    assert settings.max_cross_domain == 5


def test_snapshot_permissions_filter_the_corpus() -> None:
    allowed = _doc("memory compression allowed")
    blocked = _doc("memory compression blocked")
    snapshot = _snapshot(allowed.record_id)
    docs = permitted_docs(snapshot, (allowed, blocked))
    assert [d.record_id for d in docs] == [allowed.record_id]
