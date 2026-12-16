from __future__ import annotations

from decimal import Decimal

import pytest

from app.experiment.inventory import (
    Forecast,
    InventoryFacts,
    decide_max_policy,
    decide_mean_policy,
)

D = Decimal


def _forwards(root: str, revision: int, value: int, copies: int) -> list[Forecast]:
    return [Forecast(root_id=root, revision=revision, value=D(value)) for _ in range(copies)]


def test_initial_case() -> None:
    facts = InventoryFacts(
        stock=D(80),
        forecasts=tuple(_forwards("A", 1, 120, copies=6)),
        fragile=True,
    )
    decision = decide_max_policy(facts)
    assert decision.order_quantity == D(40)
    assert decision.expedite is True
    assert decision.protective_packaging is True


def test_correction_replaces_root_value() -> None:
    facts = InventoryFacts(
        stock=D(80),
        forecasts=(*_forwards("A", 1, 120, copies=6), Forecast("A", 2, D(90))),
        fragile=True,
    )
    decision = decide_max_policy(facts)
    assert decision.order_quantity == D(10)
    assert decision.expedite is False
    assert decision.protective_packaging is True


def test_independent_support_restores_order() -> None:
    facts = InventoryFacts(
        stock=D(80),
        forecasts=(*_forwards("A", 1, 120, copies=6), Forecast("A", 2, D(90)), Forecast("B", 1, D(120))),
        fragile=True,
    )
    decision = decide_max_policy(facts)
    assert decision.order_quantity == D(40)
    assert decision.expedite is True


def test_late_stale_forward_is_ignored() -> None:
    facts = InventoryFacts(
        stock=D(80),
        forecasts=(Forecast("A", 2, D(90)), Forecast("A", 1, D(120))),
        fragile=False,
    )
    decision = decide_max_policy(facts)
    assert decision.order_quantity == D(10)
    assert decision.expedite is False


def test_duplicate_delivery_is_one_effective_update() -> None:
    facts = InventoryFacts(
        stock=D(80),
        forecasts=(Forecast("A", 2, D(90)), Forecast("A", 2, D(90))),
        fragile=False,
    )
    assert decide_max_policy(facts).order_quantity == D(10)


def test_mean_policy_counts_each_root_once() -> None:
    facts = InventoryFacts(
        stock=D(80),
        forecasts=(*_forwards("A", 1, 120, copies=6), Forecast("B", 1, D(60))),
        fragile=False,
    )
    decision = decide_mean_policy(facts)
    assert decision.demand == D(90)
    assert decision.order_quantity == D(10)


def test_naive_mean_over_messages_falsely_expedites() -> None:
    values = [D(120)] * 6 + [D(60)]
    naive = sum(values) / len(values)
    assert round(float(naive), 2) == 111.43
    assert naive - D(80) > D(30)


def test_packaging_depends_only_on_fragile_flag() -> None:
    facts = InventoryFacts(stock=D(80), forecasts=(Forecast("A", 1, D(10)),), fragile=False)
    assert decide_max_policy(facts).protective_packaging is False


def test_empty_forecast_stream_is_undefined() -> None:
    facts = InventoryFacts(stock=D(80), forecasts=(), fragile=False)
    with pytest.raises(ValueError):
        decide_max_policy(facts)


def test_conflicting_same_revision_values_fail_closed() -> None:
    facts = InventoryFacts(
        stock=D(80),
        forecasts=(Forecast("A", 1, D(120)), Forecast("A", 1, D(90))),
        fragile=False,
    )
    with pytest.raises(ValueError):
        decide_max_policy(facts)
