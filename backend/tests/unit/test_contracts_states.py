from __future__ import annotations

import pytest

from app.domain.errors import InvalidStateTransition
from app.domain.states import check_transition
from app.domain.types import (
    FindingState,
    RunState,
    SourceVersionState,
    TransitionRecord,
)


def _record(prev: int = 1, new: int = 2) -> TransitionRecord:
    return TransitionRecord(actor="curator-1", previous_revision=prev, new_revision=new, reason="verified source")


def test_valid_transition_passes() -> None:
    check_transition("run", RunState.REQUESTED, RunState.RESERVED, _record())


def test_invalid_transition_is_rejected() -> None:
    with pytest.raises(InvalidStateTransition):
        check_transition("run", RunState.REQUESTED, RunState.MEASURED, _record())


def test_revision_must_advance_by_exactly_one() -> None:
    with pytest.raises(InvalidStateTransition):
        check_transition("run", RunState.REQUESTED, RunState.RESERVED, _record(prev=1, new=3))


def test_terminal_state_has_no_exits() -> None:
    with pytest.raises(InvalidStateTransition):
        check_transition("finding", FindingState.RETRACTED, FindingState.PROVISIONAL, _record())
    with pytest.raises(InvalidStateTransition):
        check_transition("source_version", SourceVersionState.REMOVED, SourceVersionState.VERIFIED, _record())


def test_transition_requires_reason() -> None:
    with pytest.raises(ValueError):
        TransitionRecord(actor="x", previous_revision=1, new_revision=2, reason="")


def test_reopening_returns_through_reopened() -> None:
    check_transition("finding", FindingState.SIGNED, FindingState.REOPENED, _record())
    check_transition("finding", FindingState.REOPENED, FindingState.PROVISIONAL, _record())
