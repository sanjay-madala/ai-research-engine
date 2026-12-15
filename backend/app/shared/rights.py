"""Rights enforcement (spec sections 4.3 and 1.2).

A per-artefact, per-use decision is allowed, denied or unknown. Unknown blocks
the affected use; permitted work on other artefacts continues.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from app.domain.errors import RightsDenied
from app.domain.types import RightsDecision, RightsUse


@dataclass(frozen=True)
class RightsRecord:
    use: RightsUse
    decision: RightsDecision
    basis: str
    checked_at: datetime
    responsible_role: str


def require_right(records: tuple[RightsRecord, ...], use: RightsUse) -> None:
    for record in records:
        if record.use != use:
            continue
        if record.decision is RightsDecision.ALLOWED:
            return
        raise RightsDenied(use.value, record.decision.value)
    raise RightsDenied(use.value, "unknown")
