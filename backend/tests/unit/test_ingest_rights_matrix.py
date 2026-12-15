from __future__ import annotations

from datetime import UTC, datetime

import pytest

from app.domain.errors import RightsDenied
from app.domain.types import RightsDecision, RightsUse
from app.ingest.rights_matrix import RightsMatrix
from app.shared.rights import RightsRecord

NOW = datetime(2026, 12, 16, tzinfo=UTC)


def _record(use: RightsUse, decision: RightsDecision, basis: str = "terms checked") -> RightsRecord:
    return RightsRecord(
        use=use, decision=decision, basis=basis, checked_at=NOW, responsible_role="curator"
    )


def _full_matrix(allowed_uses: tuple[RightsUse, ...], denied: RightsUse | None = None) -> RightsMatrix:
    matrix = RightsMatrix()
    for use in RightsUse:
        if use is denied:
            matrix.record("art-1", _record(use, RightsDecision.DENIED))
        elif use in allowed_uses:
            matrix.record("art-1", _record(use, RightsDecision.ALLOWED))
        else:
            matrix.record("art-1", _record(use, RightsDecision.UNKNOWN))
    return matrix


def test_allowed_use_is_permitted() -> None:
    matrix = _full_matrix((RightsUse.LOCAL_STORAGE,))

    matrix.check("art-1", RightsUse.LOCAL_STORAGE)


def test_unknown_use_blocks() -> None:
    matrix = _full_matrix(())

    with pytest.raises(RightsDenied):
        matrix.check("art-1", RightsUse.MODEL_PROCESSING)


def test_unrecorded_artefact_is_unknown() -> None:
    matrix = RightsMatrix()

    with pytest.raises(RightsDenied):
        matrix.check("missing", RightsUse.METADATA_INDEXING)


def test_status_aggregates_worst_decision() -> None:
    assert _full_matrix(tuple(RightsUse)).status("art-1") is RightsDecision.ALLOWED
    assert _full_matrix(()).status("art-1") is RightsDecision.UNKNOWN
    assert (
        _full_matrix(tuple(RightsUse), denied=RightsUse.REDISTRIBUTION).status("art-1")
        is RightsDecision.DENIED
    )


def test_denied_artefact_does_not_stop_permitted_ones() -> None:
    matrix = RightsMatrix()
    matrix.record("allowed", _record(RightsUse.LOCAL_STORAGE, RightsDecision.ALLOWED))
    matrix.record("denied", _record(RightsUse.LOCAL_STORAGE, RightsDecision.DENIED))
    matrix.record("unknown", _record(RightsUse.LOCAL_STORAGE, RightsDecision.UNKNOWN))

    permitted, blocked = matrix.filter_permitted(
        ["allowed", "denied", "unknown", "unrecorded"], RightsUse.LOCAL_STORAGE
    )

    assert permitted == ["allowed"]
    assert blocked == {
        "denied": RightsDecision.DENIED,
        "unknown": RightsDecision.UNKNOWN,
        "unrecorded": RightsDecision.UNKNOWN,
    }


def test_records_keep_basis_date_and_role() -> None:
    matrix = RightsMatrix()
    matrix.record("art-1", _record(RightsUse.EXCERPTING, RightsDecision.ALLOWED, basis="CC-BY-4.0"))

    (record,) = matrix.records("art-1")

    assert record.basis == "CC-BY-4.0"
    assert record.checked_at == NOW
    assert record.responsible_role == "curator"
