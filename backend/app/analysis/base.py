"""Analysis report contracts over an imported corpus.

Owned by the orchestrator. Implementations live in app/analysis/.

Ranking rule (deterministic): a Criticism is unresolved unless its status is
ADDRESSED or ADJUDICATED, or it is UNASSESSABLE. Its weight is
`(severity + agreement + confidence) / 3`. A paper's weight is the sum of the
weights of its unresolved criticisms, and papers rank by weight descending,
then forum ascending.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.domain.types import ObjectionCode, ObjectionState

UNRESOLVED_EXCLUDED = frozenset({ObjectionState.ADDRESSED, ObjectionState.ADJUDICATED, ObjectionState.UNASSESSABLE})


class ObjectionCount(BaseModel):
    model_config = ConfigDict(frozen=True)

    code: ObjectionCode
    count: int


class PaperRank(BaseModel):
    model_config = ConfigDict(frozen=True)

    rank: int
    work_id: uuid.UUID
    forum: str
    title: str
    year: int
    unresolved: int
    weight: float


class AnalysisReport(BaseModel):
    model_config = ConfigDict(frozen=True)

    generated_at: datetime
    snapshot_id: uuid.UUID | None = None
    total_papers: int
    papers_with_reviews: int
    reviews_total: int
    by_year: dict[int, int]
    by_objection: tuple[ObjectionCount, ...]
    top: tuple[PaperRank, ...]
    exclusions: dict[str, int] = Field(default_factory=dict)
    by_year_objection: dict[int, tuple[ObjectionCount, ...]] = Field(default_factory=dict)
    mean_severity_by_year: dict[int, float] = Field(default_factory=dict)


def objection_weight(severity: int, agreement: int, confidence: int) -> float:
    return (severity + agreement + confidence) / 3


def is_unresolved(status: ObjectionState) -> bool:
    return status not in UNRESOLVED_EXCLUDED
