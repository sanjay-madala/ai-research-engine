"""Behavioral tests for independent inventory oracle B, written from spec §17.2.

Each test encodes one row of the deterministic fixture table, plus the
mean-policy example and a few boundary cases the prose implies.
"""

from __future__ import annotations

import itertools
from decimal import Decimal
from fractions import Fraction

import pytest

from app.experiment.inventory_oracle_b import (
    Forecast,
    InventoryDecision,
    InventoryFacts,
    Policy,
    decide,
)

STOCK = 80


def _forecast(root: str, revision: int, quantity: int | Decimal) -> Forecast:
    return Forecast(root_id=root, revision=revision, quantity=quantity)


def _decide(
    forecasts: list[Forecast],
    *,
    stock: int = STOCK,
    fragile: bool = True,
    policy: Policy = Policy.MAX,
) -> InventoryDecision:
    facts = InventoryFacts(on_hand=stock, fragile=fragile, forecasts=tuple(forecasts))
    return decide(facts, policy)


def test_initial_case() -> None:
    """Stock 80, A v1 = 120, five forwards of A v1, fragile true."""
    forecasts = [_forecast("A", 1, 120), *[_forecast("A", 1, 120) for _ in range(5)]]

    decision = _decide(forecasts)

    assert decision.demand == Fraction(120)
    assert decision.order_quantity == Fraction(40)
    assert decision.expedite is True
    assert decision.protective_packaging is True


def test_correction_replaces_the_earlier_revision() -> None:
    """A v2 = 90 replaces A v1: order 10, no expedite, packaging unchanged."""
    forecasts = [
        _forecast("A", 1, 120),
        *[_forecast("A", 1, 120) for _ in range(5)],
        _forecast("A", 2, 90),
    ]

    decision = _decide(forecasts)

    assert decision.demand == Fraction(90)
    assert decision.order_quantity == Fraction(10)
    assert decision.expedite is False
    assert decision.protective_packaging is True


def test_independent_support_restores_the_larger_order() -> None:
    """A v2 = 90 plus independent B v1 = 120: order 40, expedite yes."""
    forecasts = [
        _forecast("A", 1, 120),
        *[_forecast("A", 1, 120) for _ in range(5)],
        _forecast("A", 2, 90),
        _forecast("B", 1, 120),
    ]

    decision = _decide(forecasts)

    assert decision.demand == Fraction(120)
    assert decision.order_quantity == Fraction(40)
    assert decision.expedite is True
    assert decision.protective_packaging is True


def test_late_stale_forward_is_ignored_after_correction() -> None:
    """A delayed repeat of A v1 must not undo A v2."""
    forecasts = [_forecast("A", 1, 120), _forecast("A", 2, 90), _forecast("A", 1, 120)]

    decision = _decide(forecasts)

    assert decision.demand == Fraction(90)
    assert decision.order_quantity == Fraction(10)
    assert decision.expedite is False


def test_late_stale_forward_with_a_different_value_is_ignored() -> None:
    forecasts = [_forecast("A", 2, 90), _forecast("A", 1, 999)]

    assert _decide(forecasts).demand == Fraction(90)


def test_duplicate_delivery_is_one_effective_update() -> None:
    """Receiving A v2 twice leaves the order at 10."""
    forecasts = [_forecast("A", 1, 120), _forecast("A", 2, 90), _forecast("A", 2, 90)]

    decision = _decide(forecasts)

    assert decision.demand == Fraction(90)
    assert decision.order_quantity == Fraction(10)
    assert decision.expedite is False


def test_conflicting_values_for_one_revision_are_rejected() -> None:
    with pytest.raises(ValueError, match="conflicting"):
        _decide([_forecast("A", 2, 90), _forecast("A", 2, 91)])


def test_message_order_does_not_change_the_decision() -> None:
    forecasts = [
        _forecast("A", 1, 120),
        _forecast("A", 2, 90),
        _forecast("B", 1, 60),
        _forecast("A", 2, 90),
    ]
    baseline = _decide(forecasts)

    for permutation in itertools.permutations(forecasts):
        assert _decide(list(permutation)) == baseline


def test_expedite_requires_order_strictly_above_thirty() -> None:
    at_threshold = _decide([_forecast("A", 1, 120)], stock=90)
    above_threshold = _decide([_forecast("A", 1, 120)], stock=89)

    assert at_threshold.order_quantity == Fraction(30)
    assert at_threshold.expedite is False
    assert above_threshold.order_quantity == Fraction(31)
    assert above_threshold.expedite is True


def test_order_quantity_never_goes_below_zero() -> None:
    decision = _decide([_forecast("A", 1, 10)], stock=80)

    assert decision.order_quantity == Fraction(0)
    assert decision.expedite is False


def test_packaging_depends_only_on_the_fragile_flag() -> None:
    fragile = _decide([_forecast("A", 1, 10)], fragile=True)
    sturdy = _decide([_forecast("A", 1, 10)], fragile=False)

    assert fragile.protective_packaging is True
    assert sturdy.protective_packaging is False
    assert fragile.demand == sturdy.demand
    assert fragile.order_quantity == sturdy.order_quantity


def test_mean_policy_averages_the_latest_value_per_root() -> None:
    """A = 120 and B = 60: correct mean is 90, order 10, no expedite."""
    forecasts = [_forecast("A", 1, 120)] * 6 + [_forecast("B", 1, 60)]

    decision = _decide(forecasts, policy=Policy.MEAN)

    assert decision.demand == Fraction(90)
    assert decision.order_quantity == Fraction(10)
    assert decision.expedite is False


def test_naive_mean_over_all_messages_would_falsely_expedite() -> None:
    """Counting the five extra A copies gives ~111.43 and a false expedite."""
    messages = [Fraction(120)] * 6 + [Fraction(60)]
    naive_mean = sum(messages, start=Fraction(0)) / len(messages)

    assert naive_mean == Fraction(780, 7)
    assert float(naive_mean) == pytest.approx(111.43, abs=0.01)
    assert max(Fraction(0), naive_mean - STOCK) > 30


def test_mean_policy_uses_exact_arithmetic_at_the_threshold() -> None:
    exactly_thirty = _decide(
        [_forecast("A", 1, 90), _forecast("B", 1, 90)],
        stock=60,
        policy=Policy.MEAN,
    )
    above_thirty = _decide(
        [_forecast("A", 1, 91), _forecast("B", 1, 90)],
        stock=60,
        policy=Policy.MEAN,
    )

    assert exactly_thirty.demand == Fraction(90)
    assert exactly_thirty.order_quantity == Fraction(30)
    assert exactly_thirty.expedite is False

    assert above_thirty.demand == Fraction(181, 2)
    assert above_thirty.order_quantity == Fraction(61, 2)
    assert above_thirty.expedite is True


def test_decimal_quantities_are_exact() -> None:
    decision = _decide(
        [_forecast("A", 1, Decimal("120.5")), _forecast("B", 1, Decimal("59.5"))],
        policy=Policy.MEAN,
    )

    assert decision.demand == Fraction(90)
    assert decision.order_quantity == Fraction(10)


def test_no_forecasts_is_undefined() -> None:
    with pytest.raises(ValueError):
        _decide([])


def test_revision_must_be_positive() -> None:
    with pytest.raises(ValueError):
        _forecast("A", 0, 10)
