"""Inventory oracle for the worked pilot fixture (spec section 17.2).

This is the first of two independently written oracles. A second oracle is
implemented separately and both must agree on every fixture case before any
model run (spec section 17.3).

Facts: a stock level, forecasts carrying a stable root ID and increasing
revision, and a fragile-item flag. Repeated forwards inherit the root ID.

Rules:
- Use the latest revision per root.
- max policy: demand is the maximum of the latest values.
- mean policy: demand is the mean of the latest values per root.
- Order quantity is max(0, demand - on-hand stock).
- Expedite only when the order quantity exceeds 30.
- Protective packaging depends only on the fragile flag.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True)
class Forecast:
    root_id: str
    revision: int
    value: Decimal


@dataclass(frozen=True)
class InventoryFacts:
    stock: Decimal
    forecasts: tuple[Forecast, ...]
    fragile: bool


@dataclass(frozen=True)
class InventoryDecision:
    demand: Decimal
    order_quantity: Decimal
    expedite: bool
    protective_packaging: bool


EXPEDITE_THRESHOLD = Decimal(30)


def latest_per_root(forecasts: tuple[Forecast, ...]) -> dict[str, Decimal]:
    if not forecasts:
        raise ValueError("an empty forecast stream has no defined demand")
    latest: dict[str, Forecast] = {}
    for forecast in forecasts:
        current = latest.get(forecast.root_id)
        if current is None or forecast.revision > current.revision:
            latest[forecast.root_id] = forecast
        elif forecast.revision == current.revision and forecast.value != current.value:
            raise ValueError(f"conflicting values for {forecast.root_id} revision {forecast.revision}")
    return {root: forecast.value for root, forecast in latest.items()}


def _decide(facts: InventoryFacts, demand: Decimal) -> InventoryDecision:
    order_quantity = max(Decimal(0), demand - facts.stock)
    return InventoryDecision(
        demand=demand,
        order_quantity=order_quantity,
        expedite=order_quantity > EXPEDITE_THRESHOLD,
        protective_packaging=facts.fragile,
    )


def decide_max_policy(facts: InventoryFacts) -> InventoryDecision:
    values = latest_per_root(facts.forecasts).values()
    demand = max(values, default=Decimal(0))
    return _decide(facts, demand)


def decide_mean_policy(facts: InventoryFacts) -> InventoryDecision:
    values = list(latest_per_root(facts.forecasts).values())
    demand = sum(values, Decimal(0)) / Decimal(len(values)) if values else Decimal(0)
    return _decide(facts, demand)
