"""Ledger behaviour: atomic reservations, settlement and release (spec §16.1)."""

from __future__ import annotations

import asyncio
import uuid

import pytest

from app.domain.errors import BudgetConflict, Conflict
from app.domain.types import LedgerEntry, Provenance
from app.store.postgres import PostgresStore


def make_entry(
    project_id: uuid.UUID,
    *,
    quantity: float = 100.0,
    rate: str = "usd-per-unit=1",
    reservation_id: uuid.UUID | None = None,
) -> LedgerEntry:
    return LedgerEntry(
        project_id=project_id,
        actor="test-actor",
        provenance=Provenance(source="integration-test"),
        reservation_id=reservation_id or uuid.uuid4(),
        currency="USD",
        resource="model_tokens",
        quantity=quantity,
        rate_version=rate,
        event_key=f"event-{uuid.uuid4()}",
    )


async def test_reserve_refuses_overcommit_and_settle_frees_headroom(
    store: PostgresStore, project_id: uuid.UUID
) -> None:
    ledger = store.ledger
    await ledger.set_ceiling(project_id, 1000.0)
    assert await ledger.available(project_id) == pytest.approx(1000.0)

    first = make_entry(project_id, quantity=900)
    await ledger.reserve(first)
    assert await ledger.available(project_id) == pytest.approx(100.0)

    with pytest.raises(BudgetConflict):
        await ledger.reserve(make_entry(project_id, quantity=200))

    settled = await ledger.settle(first.reservation_id, 700.0)
    assert settled.actual_cost == 700.0
    assert await ledger.available(project_id) == pytest.approx(300.0)

    second = make_entry(project_id, quantity=200)
    await ledger.reserve(second)
    assert await ledger.available(project_id) == pytest.approx(100.0)

    await ledger.release(second.reservation_id)
    assert await ledger.available(project_id) == pytest.approx(300.0)


async def test_concurrent_reservations_never_overcommit(
    store: PostgresStore, project_id: uuid.UUID
) -> None:
    ledger = store.ledger
    await ledger.set_ceiling(project_id, 1000.0)
    first = make_entry(project_id, quantity=600)
    second = make_entry(project_id, quantity=600)

    results = await asyncio.gather(ledger.reserve(first), ledger.reserve(second), return_exceptions=True)
    winners = [result for result in results if isinstance(result, LedgerEntry)]
    losers = [result for result in results if isinstance(result, BudgetConflict)]
    assert len(winners) == 1
    assert len(losers) == 1
    assert await ledger.available(project_id) == pytest.approx(400.0)


async def test_settle_unknown_reservation_is_conflict(store: PostgresStore) -> None:
    with pytest.raises(Conflict):
        await store.ledger.settle(uuid.uuid4(), 1.0)


async def test_release_unknown_reservation_is_noop(store: PostgresStore) -> None:
    await store.ledger.release(uuid.uuid4())


async def test_duplicate_reservation_id_is_conflict(
    store: PostgresStore, project_id: uuid.UUID
) -> None:
    entry = make_entry(project_id, quantity=10)
    await store.ledger.reserve(entry)
    with pytest.raises(Conflict):
        await store.ledger.reserve(entry)
    assert await store.ledger.available(project_id) == pytest.approx(10_000.0 - 10.0)


async def test_settled_reservation_cannot_be_settled_twice(
    store: PostgresStore, project_id: uuid.UUID
) -> None:
    entry = make_entry(project_id, quantity=50)
    await store.ledger.reserve(entry)
    await store.ledger.settle(entry.reservation_id, 40.0)
    with pytest.raises(Conflict):
        await store.ledger.settle(entry.reservation_id, 45.0)


async def test_invalid_rate_is_rejected(store: PostgresStore, project_id: uuid.UUID) -> None:
    from app.domain.errors import InvalidScientificInput

    with pytest.raises(InvalidScientificInput):
        await store.ledger.reserve(make_entry(project_id, rate="not-a-number"))


async def test_settle_cannot_push_spend_past_the_ceiling(
    store: PostgresStore, project_id: uuid.UUID
) -> None:
    ledger = store.ledger
    await ledger.set_ceiling(project_id, 1000.0)
    first = make_entry(project_id, quantity=900)
    await ledger.reserve(first)

    results = await asyncio.gather(
        ledger.settle(first.reservation_id, 1000.0),
        ledger.reserve(make_entry(project_id, quantity=100)),
        return_exceptions=True,
    )
    losers = [result for result in results if isinstance(result, BudgetConflict)]
    assert len(losers) == 1
    assert await ledger.available(project_id) == pytest.approx(0.0)
    assert await ledger.available(project_id) >= 0.0


async def test_settle_cannot_exceed_the_ceiling_even_without_concurrency(
    store: PostgresStore, project_id: uuid.UUID
) -> None:
    ledger = store.ledger
    await ledger.set_ceiling(project_id, 1000.0)
    first = make_entry(project_id, quantity=900)
    second = make_entry(project_id, quantity=100)
    await ledger.reserve(first)
    await ledger.reserve(second)

    with pytest.raises(BudgetConflict):
        await ledger.settle(first.reservation_id, 1000.0)

    assert await ledger.available(project_id) == pytest.approx(0.0)
