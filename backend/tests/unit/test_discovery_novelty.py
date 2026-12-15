from __future__ import annotations

from datetime import date

from app.discovery.novelty import (
    NoveltyLabel,
    NoveltyProposal,
    PriorWork,
    SearchCoverage,
    review_novelty,
)

PROPOSAL = NoveltyProposal(
    mechanism="source-identity summaries",
    regime="long-context agents",
    endpoint="stale_decision_rate",
    assumptions=("summaries preserve provenance",),
)


def _coverage(**overrides: object) -> SearchCoverage:
    base: dict[str, object] = {
        "searched_sources": ("arxiv", "openreview", "github"),
        "closest_works_inspected": 5,
        "missing_sources": (),
        "search_date": date(2026, 12, 16),
    }
    base.update(overrides)
    return SearchCoverage(**base)


def _prior(**overrides: object) -> PriorWork:
    base: dict[str, object] = {
        "work_id": "work-1",
        "title": "Source Identity in Summaries",
        "mechanism": "source-identity summaries",
        "task": "long-context agents",
        "metric": "stale_decision_rate",
    }
    base.update(overrides)
    return PriorWork(**base)


def test_equivalent_prior_experiment_closes_the_candidate() -> None:
    review = review_novelty(PROPOSAL, (_prior(equivalent_experiment=True),), _coverage())
    assert review.label is NoveltyLabel.ALREADY_ADDRESSED
    assert review.closes_candidate


def test_absence_of_prior_work_never_certifies_novelty() -> None:
    review = review_novelty(PROPOSAL, (), _coverage())
    assert review.label is NoveltyLabel.UNRESOLVED
    assert not review.closes_candidate
    assert review.review_task is None
    assert all("novel" not in label.value for label in NoveltyLabel if label is not NoveltyLabel.UNRESOLVED)


def test_inadequate_coverage_assigns_a_review_task() -> None:
    review = review_novelty(
        PROPOSAL,
        (_prior(),),
        _coverage(closest_works_inspected=1, closest_works_available=8, missing_sources=("github",), search_date=None),
    )
    assert review.label is NoveltyLabel.UNRESOLVED
    assert review.review_task is not None
    joined = " ".join(review.review_task.reasons)
    assert "search date" in joined
    assert "github" in joined
    assert "closest works" in joined


def test_zero_sources_searched_is_a_coverage_gap() -> None:
    review = review_novelty(PROPOSAL, (_prior(),), _coverage(searched_sources=()))
    assert review.label is NoveltyLabel.UNRESOLVED
    assert review.review_task is not None
    assert "no sources searched" in " ".join(review.review_task.reasons)


def test_extension_of_prior_work_is_labelled() -> None:
    review = review_novelty(PROPOSAL, (_prior(extends_proposal=True),), _coverage())
    assert review.label is NoveltyLabel.EXTENSION
    assert not review.closes_candidate


def test_replication_is_labelled_and_not_closed() -> None:
    review = review_novelty(PROPOSAL, (_prior(replicates_proposal=True),), _coverage())
    assert review.label is NoveltyLabel.REPLICATION
    assert not review.closes_candidate


def test_known_components_with_untested_combination_are_plausible() -> None:
    component_a = _prior(work_id="a", mechanism="source-identity summaries", task="retrieval")
    component_b = _prior(work_id="b", mechanism="length-matched controls", task="summarisation")
    review = review_novelty(PROPOSAL, (component_a, component_b), _coverage())
    assert review.label is NoveltyLabel.PLAUSIBLE_NEW_COMBINATION


def test_single_partial_prior_stays_unresolved() -> None:
    review = review_novelty(PROPOSAL, (_prior(task="retrieval"),), _coverage())
    assert review.label is NoveltyLabel.UNRESOLVED


def test_comparison_matrix_records_unresolved_differences() -> None:
    review = review_novelty(
        PROPOSAL,
        (_prior(task="retrieval", metric="accuracy", assumptions=("fixed budget",)),),
        _coverage(),
    )
    assert len(review.comparison_matrix) == 1
    row = review.comparison_matrix[0]
    assert row.work_id == "work-1"
    assert "retrieval" in row.unresolved_difference
    assert "accuracy" in row.unresolved_difference
    assert "fixed budget" in row.unresolved_difference


def test_equivalent_prior_closes_even_with_inadequate_coverage() -> None:
    review = review_novelty(
        PROPOSAL, (_prior(equivalent_experiment=True),), _coverage(missing_sources=("github",))
    )
    assert review.label is NoveltyLabel.ALREADY_ADDRESSED
    assert review.closes_candidate
