"""Version matching across sources (spec section 6.2).

Exact version identifiers decide identity. A shared arXiv base ID establishes
a version family, and DOI, explicit author links or venue references are strong
links across outlets. Title similarity only retrieves candidates: the same
title alone can never merge records. Ambiguous cross-source matches are routed
to a curator, and every decision carries a generated explanation.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, replace
from difflib import SequenceMatcher
from enum import StrEnum

_ARXIV_VERSION_SUFFIX = re.compile(r"v\d+$")
_NON_WORD = re.compile(r"[^a-z0-9 ]+")


def arxiv_base(identifier: str) -> str:
    return _ARXIV_VERSION_SUFFIX.sub("", identifier.strip())


def _normalize_title(title: str) -> str:
    return " ".join(_NON_WORD.sub(" ", title.casefold()).split())


def title_similarity(left: str, right: str) -> float:
    return SequenceMatcher(None, _normalize_title(left), _normalize_title(right)).ratio()


def author_overlap(left: Sequence[str], right: Sequence[str]) -> tuple[int, float]:
    left_set = {author.casefold().strip() for author in left if author.strip()}
    right_set = {author.casefold().strip() for author in right if author.strip()}
    shared = left_set & right_set
    if not left_set or not right_set:
        return 0, 0.0
    return len(shared), len(shared) / len(left_set | right_set)


class MatchKind(StrEnum):
    IDENTITY = "identity"
    FAMILY = "family"
    STRONG_LINK = "strong_link"
    CANDIDATE = "candidate"
    NONE = "none"


@dataclass(frozen=True)
class VersionIdentity:
    record_id: uuid.UUID
    source: str
    external_id: str
    source_revision: str
    title: str | None = None
    authors: tuple[str, ...] = ()
    doi: str | None = None
    arxiv_id: str | None = None
    venue: str | None = None


@dataclass(frozen=True)
class MatchDecision:
    left: uuid.UUID
    right: uuid.UUID
    kind: MatchKind
    confidence: float
    requires_curator: bool
    explanation: str
    link_key: str | None = None


@dataclass(frozen=True)
class MatchProposal:
    accepted: tuple[MatchDecision, ...]
    needs_curator: tuple[MatchDecision, ...]
    rejected: tuple[MatchDecision, ...]


def match_versions(left: VersionIdentity, right: VersionIdentity) -> MatchDecision:
    if (
        left.source == right.source
        and left.external_id == right.external_id
        and left.source_revision == right.source_revision
    ):
        return MatchDecision(
            left=left.record_id,
            right=right.record_id,
            kind=MatchKind.IDENTITY,
            confidence=1.0,
            requires_curator=False,
            explanation=(
                f"exact version identifier {left.source}:{left.external_id}:{left.source_revision}"
            ),
            link_key=f"identity:{left.source}:{left.external_id}",
        )

    if left.arxiv_id and right.arxiv_id:
        left_base, right_base = arxiv_base(left.arxiv_id), arxiv_base(right.arxiv_id)
        if left_base == right_base:
            return MatchDecision(
                left=left.record_id,
            right=right.record_id,
                kind=MatchKind.FAMILY,
                confidence=0.95,
                requires_curator=False,
                explanation=f"shared arXiv base ID {left_base} establishes a version family",
                link_key=f"arxiv:{left_base}",
            )

    if left.doi and right.doi and left.doi.casefold() == right.doi.casefold():
        return MatchDecision(
            left=left.record_id,
            right=right.record_id,
            kind=MatchKind.STRONG_LINK,
            confidence=0.9,
            requires_curator=False,
            explanation=f"same DOI {left.doi} links the records across outlets",
            link_key=f"doi:{left.doi.casefold()}",
        )

    shared, jaccard = author_overlap(left.authors, right.authors)
    if shared >= 2 and jaccard >= 0.6:
        return MatchDecision(
            left=left.record_id,
            right=right.record_id,
            kind=MatchKind.STRONG_LINK,
            confidence=0.8,
            requires_curator=False,
            explanation=f"{shared} shared authors (Jaccard {jaccard:.2f}) link the records",
            link_key=f"authors:{'|'.join(sorted(a.casefold() for a in left.authors))}",
        )

    if left.title and right.title:
        similarity = title_similarity(left.title, right.title)
        if (
            left.venue
            and right.venue
            and left.venue.casefold() == right.venue.casefold()
            and similarity >= 0.9
            and shared >= 1
        ):
            return MatchDecision(
                left=left.record_id,
            right=right.record_id,
                kind=MatchKind.STRONG_LINK,
                confidence=0.75,
                requires_curator=False,
                explanation=(
                    f"same venue {left.venue}, overlapping authors and title similarity "
                    f"{similarity:.2f} link the records"
                ),
                link_key=f"venue:{left.venue.casefold()}",
            )
        if similarity >= 0.9:
            return MatchDecision(
                left=left.record_id,
            right=right.record_id,
                kind=MatchKind.CANDIDATE,
                confidence=0.3,
                requires_curator=True,
                explanation=(
                    f"titles are {similarity:.2f} similar but a title alone cannot merge; "
                    "a curator must confirm"
                ),
                link_key=None,
            )

    return MatchDecision(
        left=left.record_id,
        right=right.record_id,
        kind=MatchKind.NONE,
        confidence=0.0,
        requires_curator=False,
        explanation="no shared identifier, author, venue or title signal",
    )


def propose_links(identities: Sequence[VersionIdentity]) -> MatchProposal:
    decisions = [
        match_versions(left, right)
        for index, left in enumerate(identities)
        for right in identities[index + 1 :]
    ]
    adjacency: dict[uuid.UUID, list[MatchDecision]] = {}
    for decision in decisions:
        if decision.kind in {MatchKind.FAMILY, MatchKind.STRONG_LINK, MatchKind.IDENTITY}:
            adjacency.setdefault(decision.left, []).append(decision)
            adjacency.setdefault(decision.right, []).append(decision)
    conflicted = {
        node
        for node, links in adjacency.items()
        if len({link.link_key for link in links}) > 1
    }
    accepted: list[MatchDecision] = []
    needs_curator: list[MatchDecision] = []
    rejected: list[MatchDecision] = []
    for decision in decisions:
        if decision.kind in {MatchKind.FAMILY, MatchKind.STRONG_LINK, MatchKind.IDENTITY}:
            if decision.left in conflicted or decision.right in conflicted:
                needs_curator.append(
                    replace(
                        decision,
                        requires_curator=True,
                        explanation=f"ambiguous cross-source match: {decision.explanation}",
                    )
                )
            else:
                accepted.append(decision)
        elif decision.kind == MatchKind.CANDIDATE:
            needs_curator.append(decision)
        else:
            rejected.append(decision)
    return MatchProposal(
        accepted=tuple(accepted), needs_curator=tuple(needs_curator), rejected=tuple(rejected)
    )
