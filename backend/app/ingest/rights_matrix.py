"""Per-artefact rights matrix (spec sections 4.3 and 1.2).

Each artefact carries one decision per use (allowed, denied or unknown) with
its basis, checked date and responsible role. Unknown blocks the affected use;
other artefacts keep working.
"""

from __future__ import annotations

from app.domain.errors import RightsDenied
from app.domain.types import RightsDecision, RightsUse
from app.shared.rights import RightsRecord, require_right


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
        for record in self.records(artefact_id):
            if record.use == use:
                return record.decision
        return RightsDecision.UNKNOWN

    def status(self, artefact_id: str) -> RightsDecision:
        decisions = {self.decision(artefact_id, use) for use in RightsUse}
        if RightsDecision.DENIED in decisions:
            return RightsDecision.DENIED
        if RightsDecision.UNKNOWN in decisions:
            return RightsDecision.UNKNOWN
        return RightsDecision.ALLOWED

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
