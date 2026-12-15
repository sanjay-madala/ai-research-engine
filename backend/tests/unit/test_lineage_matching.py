from __future__ import annotations

import uuid

from app.lineage.matching import (
    MatchKind,
    VersionIdentity,
    match_versions,
    propose_links,
)


def _identity(**overrides: object) -> VersionIdentity:
    base: dict[str, object] = {
        "record_id": uuid.uuid4(),
        "source": "arxiv",
        "external_id": "2602.21262",
        "source_revision": "v1",
        "title": "When Facts Change",
        "authors": ("Ada Lovelace", "Bo Chen"),
        "arxiv_id": "2602.21262v1",
    }
    base.update(overrides)
    return VersionIdentity(**base)  # type: ignore[arg-type]


def test_exact_version_identifier_is_identity() -> None:
    left = _identity()
    right = _identity(record_id=uuid.uuid4())
    decision = match_versions(left, right)
    assert decision.kind == MatchKind.IDENTITY
    assert decision.confidence == 1.0
    assert not decision.requires_curator


def test_shared_arxiv_base_id_establishes_a_family() -> None:
    left = _identity(arxiv_id="2602.21262v1", source_revision="v1")
    right = _identity(record_id=uuid.uuid4(), source_revision="v4", arxiv_id="2602.21262v4")
    decision = match_versions(left, right)
    assert decision.kind == MatchKind.FAMILY
    assert "2602.21262" in decision.explanation
    assert not decision.requires_curator


def test_doi_is_a_strong_link_across_outlets() -> None:
    left = _identity(source="openreview", arxiv_id=None, doi="10.1000/XYZ", title="One")
    right = _identity(
        record_id=uuid.uuid4(), source="openalex", arxiv_id=None, doi="10.1000/xyz", title="Other"
    )
    decision = match_versions(left, right)
    assert decision.kind == MatchKind.STRONG_LINK
    assert "DOI" in decision.explanation


def test_author_overlap_is_a_strong_link() -> None:
    left = _identity(arxiv_id=None, title="One")
    right = _identity(record_id=uuid.uuid4(), source="openreview", arxiv_id=None, title="Two")
    decision = match_versions(left, right)
    assert decision.kind == MatchKind.STRONG_LINK
    assert "author" in decision.explanation


def test_title_alone_never_merges() -> None:
    left = _identity(arxiv_id=None, authors=("Ada Lovelace",), title="Exactly The Same Title")
    right = _identity(
        record_id=uuid.uuid4(),
        source="openreview",
        arxiv_id=None,
        authors=("Zed Zhang",),
        title="Exactly The Same Title",
    )
    decision = match_versions(left, right)
    assert decision.kind == MatchKind.CANDIDATE
    assert decision.requires_curator
    assert "title" in decision.explanation


def test_unrelated_versions_do_not_match() -> None:
    left = _identity(arxiv_id=None, doi=None, authors=("Ada",), title="Gated Encoders")
    right = _identity(
        record_id=uuid.uuid4(),
        source="openalex",
        arxiv_id=None,
        doi=None,
        authors=("Zed",),
        title="Ocean Circulation",
    )
    decision = match_versions(left, right)
    assert decision.kind == MatchKind.NONE
    proposal = propose_links([left, right])
    assert proposal.accepted == ()
    assert proposal.needs_curator == ()


def test_conflicting_strong_links_require_a_curator_decision() -> None:
    shared = _identity(
        source="openreview", arxiv_id="1234.5678v1", doi="10.1/shared", title="A", authors=("Sharer",)
    )
    family_member = _identity(
        record_id=uuid.uuid4(),
        source="arxiv",
        arxiv_id="1234.5678v2",
        doi=None,
        title="B",
        authors=("Familys",),
    )
    doi_member = _identity(
        record_id=uuid.uuid4(),
        source="openalex",
        arxiv_id=None,
        doi="10.1/shared",
        title="C",
        authors=("Doier",),
    )
    proposal = propose_links([shared, family_member, doi_member])
    assert proposal.accepted == ()
    assert len(proposal.needs_curator) == 2
    assert all(decision.requires_curator for decision in proposal.needs_curator)
    assert all("ambiguous" in decision.explanation for decision in proposal.needs_curator)


def test_candidates_always_go_to_curator_review() -> None:
    left = _identity(arxiv_id=None, authors=("Ada",), title="Same Title")
    right = _identity(
        record_id=uuid.uuid4(), source="openreview", arxiv_id=None, authors=("Zed",), title="Same Title"
    )
    proposal = propose_links([left, right])
    assert len(proposal.needs_curator) == 1
    assert proposal.needs_curator[0].kind == MatchKind.CANDIDATE
