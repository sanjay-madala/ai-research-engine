from __future__ import annotations

from app.analysis.base import is_unresolved, objection_weight
from app.domain.types import ObjectionState


def test_unresolved_states() -> None:
    assert is_unresolved(ObjectionState.UNRESOLVED)
    assert is_unresolved(ObjectionState.PARTLY_ADDRESSED)
    assert is_unresolved(ObjectionState.DISPUTED)
    assert not is_unresolved(ObjectionState.ADDRESSED)
    assert not is_unresolved(ObjectionState.ADJUDICATED)
    assert not is_unresolved(ObjectionState.UNASSESSABLE)


def test_weight_is_the_mean_of_three_ratings() -> None:
    assert objection_weight(4, 4, 4) == 4.0
    assert objection_weight(2, 1, 3) == 2.0
