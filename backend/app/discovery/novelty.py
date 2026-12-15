"""Novelty review checklist (spec section 7.3).

The runner labels a proposal already addressed, replication, extension,
plausible new combination or unresolved. It never certifies novelty from
search absence, assigns a review task when coverage is inadequate, and an
equivalent prior experiment closes the candidate.
"""

from __future__ import annotations

from datetime import date
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class NoveltyLabel(StrEnum):
    ALREADY_ADDRESSED = "already_addressed"
    REPLICATION = "replication"
    EXTENSION = "extension"
    PLAUSIBLE_NEW_COMBINATION = "plausible_new_combination"
    UNRESOLVED = "unresolved"


class NoveltyProposal(BaseModel):
    model_config = ConfigDict(frozen=True)

    mechanism: str = Field(min_length=1)
    regime: str = Field(min_length=1)
    endpoint: str = Field(min_length=1)
    assumptions: tuple[str, ...] = ()


class PriorWork(BaseModel):
    model_config = ConfigDict(frozen=True)

    work_id: str = Field(min_length=1)
    title: str = Field(min_length=1)
    mechanism: str = Field(min_length=1)
    assumptions: tuple[str, ...] = ()
    task: str | None = None
    metric: str | None = None
    comparison: str | None = None
    equivalent_experiment: bool = False
    same_combination: bool = False
    extends_proposal: bool = False
    replicates_proposal: bool = False


class SearchCoverage(BaseModel):
    model_config = ConfigDict(frozen=True)

    searched_sources: tuple[str, ...] = ()
    closest_works_inspected: int = Field(default=0, ge=0)
    closest_works_available: int | None = Field(default=None, ge=0)
    missing_sources: tuple[str, ...] = ()
    search_date: date | None = None
    min_closest_works: int = Field(default=5, ge=1)


class ComparisonRow(BaseModel):
    model_config = ConfigDict(frozen=True)

    work_id: str
    mechanism: str
    assumptions: tuple[str, ...]
    task: str | None
    metric: str | None
    comparison: str | None
    unresolved_difference: str


class ReviewTask(BaseModel):
    model_config = ConfigDict(frozen=True)

    kind: Literal["novelty_review"] = "novelty_review"
    reasons: tuple[str, ...]


class NoveltyReview(BaseModel):
    model_config = ConfigDict(frozen=True)

    label: NoveltyLabel
    closes_candidate: bool
    comparison_matrix: tuple[ComparisonRow, ...] = ()
    review_task: ReviewTask | None = None
    reasons: tuple[str, ...] = ()


def _comparison_row(proposal: NoveltyProposal, prior: PriorWork) -> ComparisonRow:
    differences: list[str] = []
    if prior.mechanism != proposal.mechanism and not prior.same_combination:
        differences.append(f"mechanism: {prior.mechanism} vs {proposal.mechanism}")
    if prior.task and prior.task != proposal.regime:
        differences.append(f"task: {prior.task} vs {proposal.regime}")
    if prior.metric and prior.metric != proposal.endpoint:
        differences.append(f"metric: {prior.metric} vs {proposal.endpoint}")
    extra_assumptions = set(prior.assumptions) - set(proposal.assumptions)
    if extra_assumptions:
        differences.append("prior assumes: " + ", ".join(sorted(extra_assumptions)))
    return ComparisonRow(
        work_id=prior.work_id,
        mechanism=prior.mechanism,
        assumptions=prior.assumptions,
        task=prior.task,
        metric=prior.metric,
        comparison=prior.comparison,
        unresolved_difference="; ".join(differences) or "none found",
    )


def _coverage_gaps(coverage: SearchCoverage, prior_count: int) -> tuple[str, ...]:
    gaps: list[str] = []
    if coverage.search_date is None:
        gaps.append("search date missing")
    if not coverage.searched_sources:
        gaps.append("no sources searched")
    if coverage.missing_sources:
        gaps.append("missing sources: " + ", ".join(coverage.missing_sources))
    available = coverage.closest_works_available
    if available is None:
        available = prior_count
    required = min(coverage.min_closest_works, available)
    if coverage.closest_works_inspected < required:
        gaps.append(
            f"inspected {coverage.closest_works_inspected} of {required} closest works"
        )
    return tuple(gaps)


def review_novelty(
    proposal: NoveltyProposal,
    prior_works: tuple[PriorWork, ...],
    coverage: SearchCoverage,
) -> NoveltyReview:
    matrix = tuple(_comparison_row(proposal, prior) for prior in prior_works)
    equivalent = next((p for p in prior_works if p.equivalent_experiment), None)
    if equivalent is not None:
        return NoveltyReview(
            label=NoveltyLabel.ALREADY_ADDRESSED,
            closes_candidate=True,
            comparison_matrix=matrix,
            reasons=(f"equivalent prior experiment: {equivalent.title}",),
        )
    gaps = _coverage_gaps(coverage, len(prior_works))
    if gaps:
        return NoveltyReview(
            label=NoveltyLabel.UNRESOLVED,
            closes_candidate=False,
            comparison_matrix=matrix,
            review_task=ReviewTask(reasons=gaps),
            reasons=("coverage inadequate; novelty cannot be certified",),
        )
    extensions = [p for p in prior_works if p.extends_proposal]
    if extensions:
        return NoveltyReview(
            label=NoveltyLabel.EXTENSION,
            closes_candidate=False,
            comparison_matrix=matrix,
            reasons=(f"extends prior work: {extensions[0].title}",),
        )
    replications = [p for p in prior_works if p.replicates_proposal]
    if replications:
        return NoveltyReview(
            label=NoveltyLabel.REPLICATION,
            closes_candidate=False,
            comparison_matrix=matrix,
            reasons=(f"replication of: {replications[0].title}",),
        )
    mechanisms = {p.mechanism for p in prior_works}
    if len(mechanisms) >= 2 and not any(p.same_combination for p in prior_works):
        return NoveltyReview(
            label=NoveltyLabel.PLAUSIBLE_NEW_COMBINATION,
            closes_candidate=False,
            comparison_matrix=matrix,
            reasons=("each component is known but the proposed combination is untested",),
        )
    return NoveltyReview(
        label=NoveltyLabel.UNRESOLVED,
        closes_candidate=False,
        comparison_matrix=matrix,
        reasons=("no equivalent experiment located; novelty is not certified from absence",),
    )
