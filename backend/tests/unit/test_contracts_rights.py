from __future__ import annotations

from datetime import UTC, datetime

import pytest

from app.domain.errors import RightsDenied
from app.domain.types import RightsDecision, RightsUse
from app.shared.rights import RightsRecord, require_right

NOW = datetime(2026, 12, 16, tzinfo=UTC)


def _record(use: RightsUse, decision: RightsDecision) -> RightsRecord:
    return RightsRecord(use=use, decision=decision, basis="terms checked", checked_at=NOW, responsible_role="curator")


def test_allowed_use_passes() -> None:
    require_right((_record(RightsUse.LOCAL_STORAGE, RightsDecision.ALLOWED),), RightsUse.LOCAL_STORAGE)


def test_denied_use_is_forbidden() -> None:
    with pytest.raises(RightsDenied):
        require_right((_record(RightsUse.EXTERNAL_MODEL_TRANSFER, RightsDecision.DENIED),), RightsUse.EXTERNAL_MODEL_TRANSFER)


def test_unknown_blocks_the_affected_use() -> None:
    with pytest.raises(RightsDenied):
        require_right((_record(RightsUse.EXECUTION, RightsDecision.UNKNOWN),), RightsUse.EXECUTION)


def test_missing_decision_blocks_by_default() -> None:
    with pytest.raises(RightsDenied):
        require_right((), RightsUse.REDISTRIBUTION)
