from __future__ import annotations

import pytest

from app.discovery.brief import DecisionBriefInput, build_decision_brief
from app.domain.errors import InvalidScientificInput
from app.domain.types import Factor
from app.shared.scoring import compute_score


def _input(**overrides: object) -> DecisionBriefInput:
    base: dict[str, object] = {
        "question": "Does source identity reduce stale decisions after an update?",
        "strongest_objection": "The gain may come from shorter prompts.",
        "changed_condition": "A dependency-aware baseline now exists.",
        "nearest_prior_work": ("Source Identity in Summaries (work-33)",),
        "proposed_experiment": "Compare identity-preserving summaries with length-matched ones.",
        "disproof_criterion": "No difference beyond the 95% interval on stale_decision_rate.",
        "estimated_hours": 12.0,
        "spend_ceiling_usd": 40.0,
        "confidence_limits": (72.5, 83.75),
        "source_links": ("https://arxiv.org/abs/2611.19859",),
        "score": compute_score({f: 3 for f in Factor}),
    }
    base.update(overrides)
    return DecisionBriefInput(**base)


def test_complete_brief_assembles_every_section() -> None:
    brief = build_decision_brief(_input())
    assert brief.question.startswith("Does source identity")
    assert brief.nearest_prior_work == ("Source Identity in Summaries (work-33)",)
    assert brief.estimated_hours == 12.0
    assert brief.spend_ceiling_usd == 40.0
    assert brief.confidence_limits == (72.5, 83.75)
    assert brief.source_links == ("https://arxiv.org/abs/2611.19859",)
    assert brief.score_display == "75.0"
    markdown = brief.to_markdown()
    for heading in (
        "Question",
        "Strongest objection",
        "Changed condition",
        "Nearest prior work",
        "Proposed experiment",
        "Disproof criterion",
        "Estimated hours",
        "Spend ceiling",
        "Confidence limits",
        "Source links",
    ):
        assert heading in markdown


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("question", " "),
        ("strongest_objection", ""),
        ("nearest_prior_work", ()),
        ("source_links", ()),
    ],
)
def test_missing_required_section_is_rejected(field: str, value: object) -> None:
    with pytest.raises(InvalidScientificInput) as excinfo:
        build_decision_brief(_input(**{field: value}))
    assert excinfo.value.field == field


def test_negative_hours_and_ceiling_are_rejected() -> None:
    with pytest.raises(InvalidScientificInput) as hours:
        build_decision_brief(_input(estimated_hours=-1.0))
    assert hours.value.field == "estimated_hours"
    with pytest.raises(InvalidScientificInput) as ceiling:
        build_decision_brief(_input(spend_ceiling_usd=-0.01))
    assert ceiling.value.field == "spend_ceiling_usd"


def test_reversed_confidence_limits_are_rejected() -> None:
    with pytest.raises(InvalidScientificInput) as excinfo:
        build_decision_brief(_input(confidence_limits=(90.0, 60.0)))
    assert excinfo.value.field == "confidence_limits"


def test_confidence_limits_may_be_absent() -> None:
    brief = build_decision_brief(_input(confidence_limits=None, score=None))
    assert brief.confidence_limits is None
    assert brief.score_display is None
