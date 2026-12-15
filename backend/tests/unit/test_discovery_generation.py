from __future__ import annotations

import uuid

from app.discovery.generation import (
    PriorWorkRef,
    ProposalDraft,
    generate_candidates,
    skeptic_pass,
)
from app.discovery.screening import MethodProfile, RejectionLog, TaskProfile
from app.domain.types import StrategyName


def _draft(**overrides: object) -> ProposalDraft:
    base: dict[str, object] = {
        "draft_id": "draft-1",
        "claim_ids": (uuid.uuid4(),),
        "strategy": StrategyName.COMPLEMENTARY_WEAKNESSES,
        "mechanism_family": "memory",
        "regime": "long-context agents",
        "endpoint": "stale_decision_rate",
        "intervention": "preserve source identity in summaries",
        "alternative_explanation": "shorter prompts alone reduce errors",
        "prediction": "stale_decision_rate falls by 5 percentage points",
        "failure_condition": "no difference against a length-matched control",
        "minimal_experiment": "compare against a length-matched control on 30 cases",
        "evidence_ids": (uuid.uuid4(),),
    }
    base.update(overrides)
    return ProposalDraft(**base)


def test_complete_draft_becomes_one_candidate() -> None:
    result = generate_candidates((_draft(),))
    assert result.issues == ()
    assert len(result.candidates) == 1
    candidate = result.candidates[0]
    assert candidate.draft.intervention == "preserve source identity in summaries"
    assert candidate.evidence_ids == candidate.draft.evidence_ids


def test_incomplete_draft_reports_issue_per_missing_field() -> None:
    result = generate_candidates((_draft(draft_id="bad", prediction="  ", failure_condition=""),))
    assert result.candidates == ()
    assert {issue.field for issue in result.issues} == {"prediction", "failure_condition"}


def test_equivalent_proposals_deduplicate_and_keep_independent_evidence() -> None:
    evidence_a, evidence_b = uuid.uuid4(), uuid.uuid4()
    shared_claim = uuid.uuid4()
    first = _draft(
        draft_id="a",
        claim_ids=(shared_claim,),
        intervention="Preserve  Source Identity",
        evidence_ids=(evidence_a,),
    )
    second = _draft(
        draft_id="b",
        claim_ids=(shared_claim,),
        intervention="preserve source identity",
        evidence_ids=(evidence_b,),
    )
    result = generate_candidates((first, second))
    assert len(result.candidates) == 1
    candidate = result.candidates[0]
    assert candidate.equivalent_draft_ids == ("b",)
    assert set(candidate.evidence_ids) == {evidence_a, evidence_b}
    record = result.dedup[0]
    assert record.kept_draft_id == "a"
    assert record.dropped_draft_ids == ("b",)
    assert set(record.retained_evidence_ids) == {evidence_a, evidence_b}


def test_same_intervention_in_a_different_regime_is_a_distinct_candidate() -> None:
    first = _draft(draft_id="a", regime="long-context agents")
    second = _draft(draft_id="b", regime="code review")
    result = generate_candidates((first, second))
    assert len(result.candidates) == 2


def test_skeptic_names_equivalent_prior_work_as_strongest_rejection() -> None:
    candidate = generate_candidates((_draft(),)).candidates[0]
    review = skeptic_pass(
        candidate,
        (
            PriorWorkRef(
                work_id="work-33", title="Duplicate Evidence Counting", equivalent=True
            ),
        ),
    )
    assert review.recommendation == "reject"
    assert "Duplicate Evidence Counting" in review.strongest_objection


def test_skeptic_uses_alternative_explanation_and_requires_a_control() -> None:
    candidate = generate_candidates((_draft(minimal_experiment="run on 30 cases"),)).candidates[0]
    review = skeptic_pass(candidate)
    assert review.recommendation == "revise"
    assert "shorter prompts alone reduce errors" in review.strongest_objection

    controlled = generate_candidates((_draft(),)).candidates[0]
    assert skeptic_pass(controlled).recommendation == "proceed"


def test_skeptic_flags_conflicting_prior_result() -> None:
    candidate = generate_candidates((_draft(),)).candidates[0]
    review = skeptic_pass(
        candidate,
        (PriorWorkRef(work_id="w1", title="Opposite Effect Paper", task="short prompts", direction=-1),),
    )
    assert review.recommendation == "revise"
    assert "Opposite Effect Paper" in review.strongest_objection


def test_hard_incompatibility_is_screened_and_recorded_before_generation() -> None:
    log = RejectionLog()
    draft = _draft(
        method=MethodProfile(name="streaming-summary", streaming=True),
        task=TaskProfile(name="online-forecast", online=True),
    )
    first = generate_candidates((draft,), rejection_log=log)
    assert first.candidates == ()
    assert first.issues[0].field == "incompatibility"
    assert len(log.entries()) == 1

    second = generate_candidates((draft,), rejection_log=log)
    assert second.candidates == ()
    assert len(log.entries()) == 1
    assert "previously rejected" in second.issues[0].message


def test_compatible_method_and_task_still_generate() -> None:
    draft = _draft(
        method=MethodProfile(name="batch-summary"),
        task=TaskProfile(name="offline-analysis"),
    )
    result = generate_candidates((draft,), rejection_log=RejectionLog())
    assert len(result.candidates) == 1
