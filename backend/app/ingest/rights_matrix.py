"""Per-artefact rights matrix (spec sections 4.3 and 1.2).

Each artefact carries one decision per use (allowed, denied or unknown) with
its basis, checked date and responsible role. Unknown blocks the affected use;
other artefacts keep working.
"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field

from app.domain.errors import RightsDenied
from app.domain.types import RightsDecision, RightsUse
from app.shared.rights import RightsRecord, require_right


class RightsDeclarationEntry(BaseModel):
    use: RightsUse
    decision: RightsDecision
    basis: str = Field(min_length=1)
    checked_at: datetime
    responsible_role: str = Field(min_length=1)


class RightsDeclaration(BaseModel):
    artefact: str = Field(min_length=1)
    records: tuple[RightsDeclarationEntry, ...] = ()


def decision_for(records: tuple[RightsRecord, ...], use: RightsUse) -> RightsDecision:
    for record in records:
        if record.use == use:
            return record.decision
    return RightsDecision.UNKNOWN


def aggregate_status(
    records: tuple[RightsRecord, ...], uses: tuple[RightsUse, ...]
) -> RightsDecision:
    decisions = {decision_for(records, use) for use in uses}
    if RightsDecision.DENIED in decisions:
        return RightsDecision.DENIED
    if RightsDecision.UNKNOWN in decisions:
        return RightsDecision.UNKNOWN
    return RightsDecision.ALLOWED


class RightsMatrix:
    def __init__(self) -> None:
        self._records: dict[str, list[RightsRecord]] = {}

    def record(self, artefact_id: str, record: RightsRecord) -> None:
        self._records.setdefault(artefact_id, []).append(record)

    def records(self, artefact_id: str) -> tuple[RightsRecord, ...]:
        return tuple(self._records.get(artefact_id, ()))

    def check(self, artefact_id: str, use: RightsUse) -> None:
        require_right(self.records(artefact_id), use)

    def decision(self, artefact_id: str, use: RightsUse) -> RightsDecision:
        return decision_for(self.records(artefact_id), use)

    def status(self, artefact_id: str) -> RightsDecision:
        return aggregate_status(self.records(artefact_id), tuple(RightsUse))

    def filter_permitted(
        self, artefact_ids: list[str], use: RightsUse
    ) -> tuple[list[str], dict[str, RightsDecision]]:
        permitted: list[str] = []
        blocked: dict[str, RightsDecision] = {}
        for artefact_id in artefact_ids:
            try:
                self.check(artefact_id, use)
            except RightsDenied:
                blocked[artefact_id] = self.decision(artefact_id, use)
            else:
                permitted.append(artefact_id)
        return permitted, blocked
