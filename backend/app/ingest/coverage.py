"""Cohort rules and the coverage report (spec section 4.2).

Every imported record gets exactly one primary disposition, so the dispositions
sum to intake. Exclusions are dispositions too, and each carries a reason.
Counts by year, domain and code availability document the sample.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

from app.domain.types import DecisionCategory, DecisionLabelSource, SourceVersionState, Version

EXCLUDED = "excluded"


def normalize_decision(
    original: str | None, *, has_reviews: bool, venue_verified: bool
) -> tuple[DecisionCategory, DecisionLabelSource]:
    """Map a venue decision string to a category.

    A missing decision is unknown: rejection is never inferred from an absent
    acceptance record. ``has_reviews`` is accepted so callers must state what
    they know, but it cannot turn a missing decision into a rejection.
    """
    del has_reviews
    label_source = (
        DecisionLabelSource.VENUE_VERIFIED
        if venue_verified
        else DecisionLabelSource.DATASET_REPORTED
    )
    if not original:
        return DecisionCategory.UNKNOWN, label_source
    text = original.lower()
    if "withdraw" in text:
        return DecisionCategory.WITHDRAWAL, label_source
    if "desk" in text and "reject" in text:
        return DecisionCategory.DESK_REJECTION, label_source
    if "accept" in text:
        return DecisionCategory.ACCEPTANCE, label_source
    if "reject" in text:
        return DecisionCategory.PEER_REVIEWED_REJECTION, label_source
    return DecisionCategory.UNKNOWN, label_source


@dataclass(frozen=True)
class IntakeRecord:
    record_id: str
    year: int | None
    domain: str
    decision: DecisionCategory
    label_source: DecisionLabelSource
    venue_verified: bool = False
    has_code: bool = True
    exclusion_reason: str | None = None


@dataclass(frozen=True)
class CoverageReport:
    intake: int
    dispositions: dict[str, int] = field(default_factory=dict)
    exclusions: dict[str, int] = field(default_factory=dict)
    by_year: dict[int | None, int] = field(default_factory=dict)
    by_domain: dict[str, int] = field(default_factory=dict)
    by_code_availability: dict[bool, int] = field(default_factory=dict)

    def validate(self) -> None:
        if sum(self.dispositions.values()) != self.intake:
            raise ValueError(
                "primary dispositions must be mutually exclusive and sum to intake: "
                f"{sum(self.dispositions.values())} != {self.intake}"
            )
        if sum(self.by_year.values()) != self.intake:
            raise ValueError("year counts must sum to intake")
        if sum(self.by_domain.values()) != self.intake:
            raise ValueError("domain counts must sum to intake")
        if sum(self.by_code_availability.values()) != self.intake:
            raise ValueError("code availability counts must sum to intake")
        if sum(self.exclusions.values()) != self.dispositions.get(EXCLUDED, 0):
            raise ValueError("every exclusion must have a reason")


def benchmark_eligible(versions: Sequence[Version]) -> list[Version]:
    """Only verified versions may enter a benchmark snapshot.

    Manual imports and repository matches stay quarantined until a curator
    verifies them (spec sections 4.1 and 4.2).
    """
    return [version for version in versions if version.state is SourceVersionState.VERIFIED]


def primary_rejection_cohort(records: list[IntakeRecord]) -> list[IntakeRecord]:
    """Only verified peer-reviewed rejections enter the primary cohort."""
    return [
        record
        for record in records
        if record.decision is DecisionCategory.PEER_REVIEWED_REJECTION
        and record.venue_verified
        and record.exclusion_reason is None
    ]


def build_coverage_report(records: list[IntakeRecord]) -> CoverageReport:
    dispositions: dict[str, int] = {}
    exclusions: dict[str, int] = {}
    by_year: dict[int | None, int] = {}
    by_domain: dict[str, int] = {}
    by_code: dict[bool, int] = {}

    for record in records:
        if record.exclusion_reason is not None:
            if not record.exclusion_reason.strip():
                raise ValueError("every exclusion must carry a non-empty reason")
            disposition = EXCLUDED
            exclusions[record.exclusion_reason] = exclusions.get(record.exclusion_reason, 0) + 1
        else:
            disposition = record.decision.value
        dispositions[disposition] = dispositions.get(disposition, 0) + 1
        by_year[record.year] = by_year.get(record.year, 0) + 1
        by_domain[record.domain] = by_domain.get(record.domain, 0) + 1
        by_code[record.has_code] = by_code.get(record.has_code, 0) + 1

    report = CoverageReport(
        intake=len(records),
        dispositions=dispositions,
        exclusions=exclusions,
        by_year=dict(sorted(by_year.items(), key=lambda item: (item[0] is None, item[0] or 0))),
        by_domain=dict(sorted(by_domain.items())),
        by_code_availability=dict(sorted(by_code.items())),
    )
    report.validate()
    return report
