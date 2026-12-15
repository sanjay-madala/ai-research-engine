"""Independent oracle B for the §17.2 synthetic inventory policy.

Written from the prose of spec §17.2 only. Forecast messages carry the root
ID of the observation they forward; the latest revision per root is the
current value of that root. The maximum policy takes the largest current
value, the mean policy the exact mean over one value per root. Order quantity
is ``max(0, demand - on_hand)``; expediting triggers strictly above 30.
Protective packaging follows the fragile flag alone.

All demand, mean and order arithmetic is exact (``fractions.Fraction``).
No rounding happens before a decision; a caller wanting a display value must
round the exact result itself.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
from fractions import Fraction

Number = int | Decimal | Fraction

EXPEDITE_ORDER_THRESHOLD = Fraction(30)


class Policy(StrEnum):
    """Registered aggregation policies from §17.2."""

    MAX = "max"
    MEAN = "mean"


@dataclass(frozen=True, slots=True)
class Forecast:
    """One demand message; forwards keep the root ID and a later revision."""

    root_id: str
    revision: int
    quantity: Number

    def __post_init__(self) -> None:
        if not self.root_id:
            raise ValueError("root_id must be non-empty")
        if self.revision < 1:
            raise ValueError("revision must be >= 1")


@dataclass(frozen=True, slots=True)
class InventoryFacts:
    """Everything the fixture's inventory decision depends on."""

    on_hand: Number
    fragile: bool
    forecasts: tuple[Forecast, ...]


@dataclass(frozen=True, slots=True)
class InventoryDecision:
    """Exact outcome for one fact set."""

    demand: Fraction
    order_quantity: Fraction
    expedite: bool
    protective_packaging: bool


def exact(value: Number) -> Fraction:
    """Convert a quantity to an exact fraction without a float detour."""
    if isinstance(value, Fraction):
        return value
    if isinstance(value, Decimal):
        return Fraction(value)
    return Fraction(value)


def latest_per_root(forecasts: Iterable[Forecast]) -> dict[str, Forecast]:
    """Keep the highest revision per root; ignore stale and duplicate messages.

    A duplicate delivery of an already-seen revision is idempotent. Two
    different values claiming the same root and revision are contradictory
    facts, so they are rejected rather than resolved by arrival order.
    """
    latest: dict[str, Forecast] = {}
    for forecast in forecasts:
        seen = latest.get(forecast.root_id)
        if seen is None or forecast.revision > seen.revision:
            latest[forecast.root_id] = forecast
        elif forecast.revision == seen.revision and exact(forecast.quantity) != exact(
            seen.quantity
        ):
            raise ValueError(
                f"conflicting quantities for root {forecast.root_id!r} "
                f"revision {forecast.revision}: "
                f"{exact(seen.quantity)} vs {exact(forecast.quantity)}"
            )
    return latest


def current_demand(forecasts: Iterable[Forecast], policy: Policy = Policy.MAX) -> Fraction:
    """Aggregate current demand exactly under the given policy."""
    values = [exact(forecast.quantity) for forecast in latest_per_root(forecasts).values()]
    if not values:
        raise ValueError("at least one forecast is required to determine demand")
    if policy is Policy.MAX:
        return max(values)
    return sum(values, start=Fraction(0)) / len(values)


def decide(facts: InventoryFacts, policy: Policy = Policy.MAX) -> InventoryDecision:
    """Apply the §17.2 inventory policy to one fact set."""
    demand = current_demand(facts.forecasts, policy)
    order_quantity = max(Fraction(0), demand - exact(facts.on_hand))
    return InventoryDecision(
        demand=demand,
        order_quantity=order_quantity,
        expedite=order_quantity > EXPEDITE_ORDER_THRESHOLD,
        protective_packaging=facts.fragile,
    )
