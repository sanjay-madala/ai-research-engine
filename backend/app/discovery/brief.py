"""Decision-brief payload assembly (spec section 13).

Every recommendation opens to a one-page brief: question, strongest
objection, changed condition, nearest prior work, proposed experiment,
disproof criterion, estimated hours, spend ceiling, confidence limits and
source links.
"""

from __future__ import annotations

import math

from pydantic import BaseModel, ConfigDict, Field

from app.domain.errors import InvalidScientificInput
from app.shared.scoring import ScoreResult


class DecisionBriefInput(BaseModel):
    model_config = ConfigDict(frozen=True)

    question: str = ""
    strongest_objection: str = ""
    changed_condition: str = ""
    nearest_prior_work: tuple[str, ...] = ()
    proposed_experiment: str = ""
    disproof_criterion: str = ""
    estimated_hours: float = 0.0
    spend_ceiling_usd: float = 0.0
    confidence_limits: tuple[float, float] | None = None
    source_links: tuple[str, ...] = ()
    score: ScoreResult | None = None


class DecisionBrief(BaseModel):
    model_config = ConfigDict(frozen=True)

    question: str
    strongest_objection: str
    changed_condition: str
    nearest_prior_work: tuple[str, ...]
    proposed_experiment: str
    disproof_criterion: str
    estimated_hours: float = Field(ge=0)
    spend_ceiling_usd: float = Field(ge=0)
    confidence_limits: tuple[float, float] | None = None
    source_links: tuple[str, ...]
    score_display: str | None = None

    def to_markdown(self) -> str:
        limits = (
            f"[{self.confidence_limits[0]:.2f}, {self.confidence_limits[1]:.2f}]"
            if self.confidence_limits
            else "not estimated"
        )
        lines = [
            "# Decision brief",
            "",
            f"**Question** - {self.question}",
            "",
            f"**Strongest objection** - {self.strongest_objection}",
            "",
            f"**Changed condition** - {self.changed_condition}",
            "",
            "**Nearest prior work**",
            *[f"- {work}" for work in self.nearest_prior_work],
            "",
            f"**Proposed experiment** - {self.proposed_experiment}",
            "",
            f"**Disproof criterion** - {self.disproof_criterion}",
            "",
            f"**Estimated hours** - {self.estimated_hours:g}",
            "",
            f"**Spend ceiling** - ${self.spend_ceiling_usd:.2f} (a score cannot approve spending)",
            "",
            f"**Confidence limits** - {limits}",
            "",
            "**Source links**",
            *[f"- {link}" for link in self.source_links],
        ]
        if self.score_display:
            lines.extend(["", f"**Priority score** - {self.score_display}"])
        return "\n".join(lines)


def _require_text(name: str, value: str) -> None:
    if not value.strip():
        raise InvalidScientificInput("brief_incomplete", f"{name} is required", field=name)


def build_decision_brief(data: DecisionBriefInput) -> DecisionBrief:
    _require_text("question", data.question)
    _require_text("strongest_objection", data.strongest_objection)
    _require_text("changed_condition", data.changed_condition)
    if not data.nearest_prior_work:
        raise InvalidScientificInput(
            "brief_incomplete", "at least one nearest prior work is required", field="nearest_prior_work"
        )
    _require_text("proposed_experiment", data.proposed_experiment)
    _require_text("disproof_criterion", data.disproof_criterion)
    if not math.isfinite(data.estimated_hours) or data.estimated_hours < 0:
        raise InvalidScientificInput(
            "brief_invalid", "estimated_hours must be a finite non-negative number", field="estimated_hours"
        )
    if not math.isfinite(data.spend_ceiling_usd) or data.spend_ceiling_usd < 0:
        raise InvalidScientificInput(
            "brief_invalid",
            "spend_ceiling_usd must be a finite non-negative number",
            field="spend_ceiling_usd",
        )
    if data.confidence_limits is not None:
        low, high = data.confidence_limits
        if not (math.isfinite(low) and math.isfinite(high)) or low > high:
            raise InvalidScientificInput(
                "brief_invalid",
                "confidence limits must be finite with low <= high",
                field="confidence_limits",
            )
    if not data.source_links:
        raise InvalidScientificInput(
            "brief_incomplete", "at least one source link is required", field="source_links"
        )
    return DecisionBrief(
        question=data.question,
        strongest_objection=data.strongest_objection,
        changed_condition=data.changed_condition,
        nearest_prior_work=data.nearest_prior_work,
        proposed_experiment=data.proposed_experiment,
        disproof_criterion=data.disproof_criterion,
        estimated_hours=data.estimated_hours,
        spend_ceiling_usd=data.spend_ceiling_usd,
        confidence_limits=data.confidence_limits,
        source_links=data.source_links,
        score_display=data.score.display if data.score else None,
    )
