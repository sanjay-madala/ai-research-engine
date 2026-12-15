"""Claim-level classification across versions (spec section 6.2).

For each related version every earlier claim is classified as retained,
narrowed, extended, corrected, contradicted, absent or uncertain, with a
field-level difference and the supporting spans from both versions. A claim
dropped from a revision stays open: absence from a paper is not evidence that
the question was settled.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Literal

from app.domain.types import Claim, ClaimType, VersionClaimStatus

_FIELDS = (
    "claim_type",
    "population",
    "intervention",
    "comparator",
    "outcome",
    "conditions",
    "uncertainty",
)
_NUMBER = re.compile(r"\d+(?:\.\d+)?")
_SAMPLE_COUNT = re.compile(
    r"(\d+)\s+(?:datasets|seeds|runs|tasks|samples|models|subjects|examples|participants)",
    re.IGNORECASE,
)
_NON_WORD = re.compile(r"[^a-z0-9.% ]+")
_OPPOSITE_STEMS: tuple[tuple[str, str], ...] = (
    ("improv", "degrad"),
    ("improv", "worsen"),
    ("increas", "decreas"),
    ("increas", "reduc"),
    ("higher", "lower"),
    ("better", "worse"),
    ("gain", "loss"),
)
_NARROW_MARKERS = frozenset(
    {"only", "within", "subset", "under", "single", "fewer", "smaller", "restricted", "excluding"}
)
_EXTEND_MARKERS = frozenset(
    {"across", "all", "larger", "more", "additional", "multiple", "also", "extends", "new"}
)
_STOPWORDS = frozenset(
    ["the", "a", "an", "and", "or", "of", "to", "in", "on", "for", "with", "by", "is", "are", "was", "were", "be", "this", "that", "it", "its", "as", "at", "from", "we", "our", "their", "they", "not", "no", "can", "could", "should", "would", "may", "might", "into"]
)


def _normalize(text: str) -> str:
    return " ".join(_NON_WORD.sub(" ", text.casefold()).split())


def _tokens(text: str) -> set[str]:
    return {
        token
        for token in _normalize(text).split()
        if token not in _STOPWORDS and len(token) > 2
    }


def _numbers(text: str) -> tuple[str, ...]:
    return tuple(_NUMBER.findall(text))


def _sample_counts(text: str) -> tuple[int, ...]:
    return tuple(int(value) for value in _SAMPLE_COUNT.findall(text))


def _similarity(left: str, right: str) -> float:
    return SequenceMatcher(None, _normalize(left), _normalize(right)).ratio()


@dataclass(frozen=True)
class ClaimView:
    claim_id: uuid.UUID
    text: str
    claim_type: ClaimType | None = None
    population: str | None = None
    intervention: str | None = None
    comparator: str | None = None
    outcome: str | None = None
    conditions: str | None = None
    uncertainty: str | None = None
    evidence_span_ids: tuple[uuid.UUID, ...] = ()

    @classmethod
    def from_claim(cls, claim: Claim) -> ClaimView:
        return cls(
            claim_id=claim.id,
            text=claim.text,
            claim_type=claim.claim_type,
            population=claim.population,
            intervention=claim.intervention,
            comparator=claim.comparator,
            outcome=claim.outcome,
            conditions=claim.conditions,
            uncertainty=claim.uncertainty,
            evidence_span_ids=claim.evidence_ids,
        )


@dataclass(frozen=True)
class FieldDifference:
    field: str
    earlier: str | None
    later: str | None
    kind: Literal["added", "removed", "changed"]


@dataclass(frozen=True)
class ClaimDifference:
    earlier_claim_id: uuid.UUID
    later_claim_id: uuid.UUID | None
    status: VersionClaimStatus
    similarity: float
    field_differences: tuple[FieldDifference, ...]
    supporting_span_ids: tuple[uuid.UUID, ...]
    remains_open: bool
    explanation: str


@dataclass(frozen=True)
class VersionClaimReport:
    differences: tuple[ClaimDifference, ...]
    added_claim_ids: tuple[uuid.UUID, ...]


def field_differences(earlier: ClaimView, later: ClaimView) -> tuple[FieldDifference, ...]:
    differences: list[FieldDifference] = []
    for name in _FIELDS:
        old = getattr(earlier, name)
        new = getattr(later, name)
        old_text = old.value if isinstance(old, ClaimType) else old
        new_text = new.value if isinstance(new, ClaimType) else new
        if old_text == new_text:
            continue
        if old_text is None:
            kind: Literal["added", "removed", "changed"] = "added"
        elif new_text is None:
            kind = "removed"
        else:
            kind = "changed"
        differences.append(
            FieldDifference(field=name, earlier=old_text, later=new_text, kind=kind)
        )
    old_numbers, new_numbers = _numbers(earlier.text), _numbers(later.text)
    if old_numbers != new_numbers:
        differences.append(
            FieldDifference(
                field="numbers",
                earlier=", ".join(old_numbers) or None,
                later=", ".join(new_numbers) or None,
                kind="changed" if old_numbers and new_numbers else ("removed" if old_numbers else "added"),
            )
        )
    return tuple(differences)


def _supporting_spans(earlier: ClaimView, later: ClaimView) -> tuple[uuid.UUID, ...]:
    spans = list(earlier.evidence_span_ids)
    spans.extend(span for span in later.evidence_span_ids if span not in spans)
    return tuple(spans)


def _contradicts(earlier: ClaimView, later: ClaimView) -> bool:
    old, new = earlier.text.casefold(), later.text.casefold()
    if not _tokens(earlier.text) & _tokens(later.text):
        return False
    return any(
        (first in old and second in new) or (second in old and first in new)
        for first, second in _OPPOSITE_STEMS
    )


def _markers(text: str) -> set[str]:
    return {token for token in _normalize(text).split() if token in _NARROW_MARKERS | _EXTEND_MARKERS}


def _sample_delta(earlier: ClaimView, later: ClaimView) -> int | None:
    """None when a sample count is missing on either side: unknown is not unchanged."""
    old, new = sum(_sample_counts(earlier.text)), sum(_sample_counts(later.text))
    if not old or not new or old == new:
        return None
    return 1 if new > old else -1


def _corrects(earlier: ClaimView, later: ClaimView, differences: Sequence[FieldDifference]) -> bool:
    for difference in differences:
        if difference.field == "numbers":
            return True
        if difference.field in {"comparator", "outcome", "uncertainty", "claim_type"}:
            return True
    return False


def classify_claim_pair(earlier: ClaimView, later: ClaimView) -> ClaimDifference:
    similarity = _similarity(earlier.text, later.text)
    differences = field_differences(earlier, later)
    spans = _supporting_spans(earlier, later)

    def result(status: VersionClaimStatus, explanation: str) -> ClaimDifference:
        return ClaimDifference(
            earlier_claim_id=earlier.claim_id,
            later_claim_id=later.claim_id,
            status=status,
            similarity=similarity,
            field_differences=differences,
            supporting_span_ids=spans,
            remains_open=False,
            explanation=explanation,
        )

    if _contradicts(earlier, later):
        return result(VersionClaimStatus.CONTRADICTED, "the claim's direction was reversed")

    sample = _sample_delta(earlier, later)
    if sample is not None and sample > 0:
        return result(VersionClaimStatus.EXTENDED, "the evaluated sample grew")
    if sample is not None and sample < 0:
        return result(VersionClaimStatus.NARROWED, "the evaluated sample shrank")

    old_markers, new_markers = _markers(earlier.text), _markers(later.text)
    narrow_added = bool((new_markers & _NARROW_MARKERS) - old_markers)
    extend_added = bool((new_markers & _EXTEND_MARKERS) - old_markers)
    if narrow_added and extend_added:
        return result(VersionClaimStatus.UNCERTAIN, "the revision both narrows and extends the claim")
    if (
        any(d.field == "numbers" and d.kind == "removed" for d in differences)
        and not narrow_added
        and not extend_added
    ):
        return result(
            VersionClaimStatus.UNCERTAIN,
            "a reported value disappeared; the direction of the change is unknown",
        )
    if _corrects(earlier, later, differences):
        return result(VersionClaimStatus.CORRECTED, "a reported value or field was corrected")
    if narrow_added:
        return result(VersionClaimStatus.NARROWED, "the revision adds a restriction")
    if extend_added:
        return result(VersionClaimStatus.EXTENDED, "the revision broadens the evaluation")
    if not differences and similarity >= 0.8:
        return result(VersionClaimStatus.RETAINED, "the claim is unchanged in substance")
    return result(VersionClaimStatus.UNCERTAIN, "the revision is too different to classify with confidence")


def compare_versions(
    earlier_claims: Sequence[ClaimView], later_claims: Sequence[ClaimView]
) -> VersionClaimReport:
    pairs = sorted(
        (
            (_similarity(earlier.text, other.text), index, other)
            for index, earlier in enumerate(earlier_claims)
            for other in later_claims
        ),
        key=lambda item: (-item[0], item[1], str(item[2].claim_id)),
    )
    matched: dict[int, ClaimView] = {}
    used: set[uuid.UUID] = set()
    for similarity, index, other in pairs:
        if similarity < 0.5 or index in matched or other.claim_id in used:
            continue
        matched[index] = other
        used.add(other.claim_id)
    differences: list[ClaimDifference] = []
    for index, earlier in enumerate(earlier_claims):
        later = matched.get(index)
        if later is None:
            differences.append(
                ClaimDifference(
                    earlier_claim_id=earlier.claim_id,
                    later_claim_id=None,
                    status=VersionClaimStatus.ABSENT,
                    similarity=0.0,
                    field_differences=(),
                    supporting_span_ids=earlier.evidence_span_ids,
                    remains_open=True,
                    explanation=(
                        "claim dropped from the revision; the underlying question remains open"
                    ),
                )
            )
        else:
            differences.append(classify_claim_pair(earlier, later))
    added = tuple(claim.claim_id for claim in later_claims if claim.claim_id not in used)
    return VersionClaimReport(differences=tuple(differences), added_claim_ids=added)
