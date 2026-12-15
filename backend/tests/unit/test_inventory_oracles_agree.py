"""Differential test: the two independently written oracles must agree.

Spec §17.3 requires both evaluators to agree on every fixture case before any
model run. Oracle A (``app.experiment.inventory``) represents quantities as
``Decimal``; oracle B (``app.experiment.inventory_oracle_b``) keeps exact
``Fraction`` arithmetic. For the max policy every value is an integer, so the
comparison is exact. For the mean policy the mean can be a repeating decimal:
oracle A rounds it to the 28-digit Decimal context, so numeric fields are
compared within that documented rounding while the actual decision (expedite,
protective packaging) is always compared exactly.
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction

from app.experiment.inventory import (
    Forecast as ForecastA,
)
from app.experiment.inventory import (
    InventoryDecision as DecisionA,
)
from app.experiment.inventory import (
    InventoryFacts as FactsA,
)
from app.experiment.inventory import (
    decide_max_policy,
    decide_mean_policy,
)
from app.experiment.inventory_oracle_b import (
    Forecast as ForecastB,
)
from app.experiment.inventory_oracle_b import (
    InventoryDecision as DecisionB,
)
from app.experiment.inventory_oracle_b import (
    InventoryFacts as FactsB,
)
from app.experiment.inventory_oracle_b import (
    Policy as PolicyB,
)
from app.experiment.inventory_oracle_b import (
    decide as decide_b,
)

RANDOM_CASES = 250
SEED = 20261216
DECIMAL_CONTEXT_TOLERANCE = Fraction(1, 10**24)


@dataclass(frozen=True)
class Message:
    root: str
    revision: int
    quantity: int


def _decide_a(messages: list[Message], stock: int, fragile: bool, policy: str) -> DecisionA:
    facts = FactsA(
        stock=Decimal(stock),
        forecasts=tuple(
            ForecastA(root_id=m.root, revision=m.revision, value=Decimal(m.quantity))
            for m in messages
        ),
        fragile=fragile,
    )
    return decide_max_policy(facts) if policy == "max" else decide_mean_policy(facts)


def _decide_b(messages: list[Message], stock: int, fragile: bool, policy: str) -> DecisionB:
    facts = FactsB(
        on_hand=stock,
        fragile=fragile,
        forecasts=tuple(
            ForecastB(root_id=m.root, revision=m.revision, quantity=m.quantity)
            for m in messages
        ),
    )
    return decide_b(facts, PolicyB.MAX if policy == "max" else PolicyB.MEAN)


def _assert_agree(first: DecisionA, second: DecisionB, *, policy: str) -> None:
    assert first.expedite == second.expedite
    assert first.protective_packaging == second.protective_packaging
    if policy == "max":
        assert Fraction(first.demand) == second.demand
        assert Fraction(first.order_quantity) == second.order_quantity
    else:
        assert abs(Fraction(first.demand) - second.demand) <= DECIMAL_CONTEXT_TOLERANCE
        assert (
            abs(Fraction(first.order_quantity) - second.order_quantity)
            <= DECIMAL_CONTEXT_TOLERANCE
        )


def _assert_agrees_on_all_policies(messages: list[Message], stock: int, fragile: bool) -> None:
    for policy in ("max", "mean"):
        _assert_agree(
            _decide_a(messages, stock, fragile, policy),
            _decide_b(messages, stock, fragile, policy),
            policy=policy,
        )


def test_fixture_table_cases_agree() -> None:
    initial = [Message("A", 1, 120)] + [Message("A", 1, 120)] * 5
    correction = [*initial, Message("A", 2, 90)]
    independent_support = [*correction, Message("B", 1, 120)]
    late_stale_forward = [Message("A", 1, 120), Message("A", 2, 90), Message("A", 1, 120)]
    duplicate_delivery = [Message("A", 1, 120), Message("A", 2, 90), Message("A", 2, 90)]
    mean_example = [Message("A", 1, 120)] * 6 + [Message("B", 1, 60)]

    for messages in (
        initial,
        correction,
        independent_support,
        late_stale_forward,
        duplicate_delivery,
        mean_example,
    ):
        _assert_agrees_on_all_policies(messages, stock=80, fragile=True)


def test_fixture_max_policy_matches_the_expected_table() -> None:
    initial = [Message("A", 1, 120)] + [Message("A", 1, 120)] * 5
    correction = [*initial, Message("A", 2, 90)]
    independent_support = [*correction, Message("B", 1, 120)]

    assert _decide_a(initial, 80, True, "max").order_quantity == Decimal(40)
    assert _decide_a(correction, 80, True, "max").order_quantity == Decimal(10)
    assert _decide_a(independent_support, 80, True, "max").order_quantity == Decimal(40)


def _random_messages(rng: random.Random) -> list[Message]:
    roots = [f"root-{index}" for index in range(rng.randint(1, 5))]
    messages: list[Message] = []
    for root in roots:
        latest_revision = rng.randint(1, 4)
        for revision in range(1, latest_revision + 1):
            quantity = rng.randint(0, 200)
            copies = rng.choice([1, 1, 1, 2, 5])
            messages.extend(Message(root, revision, quantity) for _ in range(copies))
    rng.shuffle(messages)
    return messages


def test_randomized_facts_agree() -> None:
    rng = random.Random(SEED)
    for _ in range(RANDOM_CASES):
        _assert_agrees_on_all_policies(
            _random_messages(rng),
            stock=rng.randint(0, 200),
            fragile=rng.random() < 0.5,
        )
