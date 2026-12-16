"""Behavioural tests for the durable Postgres store (task A)."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import pytest
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.domain.errors import Conflict, RevisionConflict
from app.domain.types import Provenance, Version, Work, utc_now
from app.store.postgres import PostgresStore


async def test_roundtrip_and_project_scoping(
    store: PostgresStore, project_id: uuid.UUID, make_work: Callable[..., Work]
) -> None:
    work = make_work()
    assert await store.works.create(work) == work
    assert await store.works.get(project_id, work.id) == work

    other_project = uuid.uuid4()
    assert await store.works.get(other_project, work.id) is None
    items, cursor = await store.works.list(other_project)
    assert items == []
    assert cursor is None


async def test_duplicate_record_is_conflict(
    store: PostgresStore, make_work: Callable[..., Work]
) -> None:
    work = make_work()
    await store.works.create(work)
    with pytest.raises(Conflict):
        await store.works.create(work)
    items, _ = await store.works.list(work.project_id)
    assert len(items) == 1


async def test_version_identity_is_unique(
    store: PostgresStore,
    make_work: Callable[..., Work],
    make_version: Callable[..., Version],
) -> None:
    work = await store.works.create(make_work())
    version = make_version(work.id)
    await store.versions.create(version)

    duplicate = make_version(
        work.id,
        source=version.source,
        external_id=version.external_id,
        source_revision=version.source_revision,
    )
    with pytest.raises(Conflict):
        await store.versions.create(duplicate)

    # A different source revision for the same paper is a distinct version.
    other = make_version(
        work.id,
        source=version.source,
        external_id=version.external_id,
        source_revision="v2",
    )
    await store.versions.create(other)


async def test_update_is_optimistic(
    store: PostgresStore, make_work: Callable[..., Work]
) -> None:
    work = await store.works.create(make_work())
    updated = work.model_copy(update={"revision": 2, "topic": "agents", "updated_at": utc_now()})
    assert await store.works.update(updated, 1) == updated

    stale = work.model_copy(update={"revision": 2, "topic": "stale", "updated_at": utc_now()})
    with pytest.raises(RevisionConflict):
        await store.works.update(stale, 1)


async def test_two_concurrent_updates_with_same_expected_revision(
    store: PostgresStore, make_work: Callable[..., Work]
) -> None:
    work = await store.works.create(make_work())
    first = work.model_copy(update={"revision": 2, "topic": "first", "updated_at": utc_now()})
    second = work.model_copy(update={"revision": 2, "topic": "second", "updated_at": utc_now()})

    results = await asyncio.gather(
        store.works.update(first, 1),
        store.works.update(second, 1),
        return_exceptions=True,
    )
    winners = [result for result in results if isinstance(result, Work)]
    losers = [result for result in results if isinstance(result, RevisionConflict)]
    assert len(winners) == 1
    assert len(losers) == 1
    stored = await store.works.get(work.project_id, work.id)
    assert stored is not None
    assert stored.revision == 2


async def test_update_appends_audit_event_in_same_transaction(
    store: PostgresStore, project_id: uuid.UUID, make_work: Callable[..., Work]
) -> None:
    work = await store.works.create(make_work())
    updated = work.model_copy(update={"revision": 2, "topic": "changed", "updated_at": utc_now()})
    await store.works.update(updated, 1)

    events = await store.audit.list_for(project_id, work.id)
    assert len(events) == 1
    event = events[0]
    assert event.entity_type == "Work"
    assert event.entity_id == work.id
    assert event.prior_revision == 1
    assert event.operation == "update"
    assert event.actor == "test-actor"
    assert event.project_id == project_id


async def test_failed_update_does_not_append_audit(
    store: PostgresStore, project_id: uuid.UUID, make_work: Callable[..., Work]
) -> None:
    work = await store.works.create(make_work())
    with pytest.raises(RevisionConflict):
        await store.works.update(
            work.model_copy(update={"revision": 2, "updated_at": utc_now()}), 7
        )
    assert await store.audit.list_for(project_id, work.id) == []


async def test_audit_table_is_append_only(
    store: PostgresStore,
    make_work: Callable[..., Work],
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    work = await store.works.create(make_work())
    await store.works.update(
        work.model_copy(update={"revision": 2, "updated_at": utc_now()}), 1
    )

    with pytest.raises(DBAPIError):
        async with session_factory() as session:
            await session.execute(text("UPDATE audit_events SET reason = 'tampered'"))
            await session.commit()

    with pytest.raises(DBAPIError):
        async with session_factory() as session:
            await session.execute(text("DELETE FROM audit_events"))
            await session.commit()


async def test_cursor_pagination_is_stable_under_inserts(
    store: PostgresStore, project_id: uuid.UUID, make_work: Callable[..., Work]
) -> None:
    base = datetime(2026, 1, 1, tzinfo=UTC)
    originals = []
    for minute in range(5):
        stamp = base + timedelta(minutes=minute)
        originals.append(await store.works.create(make_work(created_at=stamp, updated_at=stamp)))

    page1, cursor = await store.works.list(project_id, limit=2)
    assert [item.id for item in page1] == [originals[0].id, originals[1].id]
    assert cursor is not None

    # One insert lands before the cursor position, one after it.
    before = base + timedelta(seconds=30)
    inserted_before = await store.works.create(make_work(created_at=before, updated_at=before))
    after = base + timedelta(minutes=10)
    inserted_after = await store.works.create(make_work(created_at=after, updated_at=after))

    seen = [item.id for item in page1]
    while cursor is not None:
        page, cursor = await store.works.list(project_id, cursor=cursor, limit=2)
        seen.extend(item.id for item in page)

    assert seen[:5] == [item.id for item in originals]
    assert len(seen) == len(set(seen))
    assert inserted_after.id in seen
    assert inserted_before.id not in seen


async def test_malformed_cursor_is_rejected(
    store: PostgresStore, project_id: uuid.UUID
) -> None:
    from app.domain.errors import InvalidScientificInput

    with pytest.raises(InvalidScientificInput):
        await store.works.list(project_id, cursor="not-a-cursor")


async def test_repository_accepts_every_record_type(store: PostgresStore, project_id: uuid.UUID) -> None:
    """Every Store attribute is wired to a working repository."""
    names = [
        "works",
        "versions",
        "submissions",
        "evidence_spans",
        "claims",
        "mechanisms",
        "criticisms",
        "relations",
        "snapshots",
        "candidates",
        "search_logs",
        "protocols",
        "runs",
        "findings",
    ]
    for name in names:
        repository = getattr(store, name)
        items, cursor = await repository.list(project_id)
        assert items == [] and cursor is None
    assert store.audit is not None
    assert store.ledger is not None
    assert store.idempotency is not None
    assert store.artifacts is not None


async def test_payload_keeps_full_record_shape(
    store: PostgresStore, project_id: uuid.UUID, make_work: Callable[..., Work]
) -> None:
    """R8: envelope columns are indexed copies; the payload round-trips exactly."""
    work = make_work(
        aliases=("arxiv:2401.00001", "openreview:abc"),
        topic="agent memory",
        family_id=uuid.uuid4(),
        provenance=Provenance(source="openreview", source_version="v2", extractor="adapter-v1"),
    )
    await store.works.create(work)
    loaded = await store.works.get(project_id, work.id)
    assert loaded is not None
    assert loaded.model_dump() == work.model_dump()
    assert isinstance(loaded.aliases, tuple)


async def test_update_pins_created_at_to_the_stored_envelope(
    store: PostgresStore, project_id: uuid.UUID, make_work: Callable[..., Work]
) -> None:
    work = await store.works.create(make_work())
    rewritten = work.model_copy(
        update={
            "revision": 2,
            "created_at": work.created_at - timedelta(days=1),
            "updated_at": utc_now(),
        }
    )
    await store.works.update(rewritten, 1)

    stored = await store.works.get(project_id, work.id)
    assert stored is not None
    assert stored.created_at == work.created_at
    items, _ = await store.works.list(project_id)
    assert items[0].created_at == work.created_at


async def test_audit_event_carries_the_request_correlation_id(
    store: PostgresStore, project_id: uuid.UUID, make_work: Callable[..., Work]
) -> None:
    from app.store.postgres import correlation_scope

    work = await store.works.create(make_work())
    correlation_id = uuid.uuid4()
    with correlation_scope(correlation_id):
        await store.works.update(
            work.model_copy(update={"revision": 2, "updated_at": utc_now()}), 1
        )

    events = await store.audit.list_for(project_id, work.id)
    assert len(events) == 1
    assert events[0].correlation_id == correlation_id


async def test_migration_is_repeatable_after_downgrade(migration_config: Config) -> None:
    from alembic import command

    await asyncio.to_thread(command.downgrade, migration_config, "base")
    await asyncio.to_thread(command.upgrade, migration_config, "head")
    await asyncio.to_thread(command.upgrade, migration_config, "head")


async def test_idempotency_get_put_is_project_scoped_and_strict(
    store: PostgresStore, project_id: uuid.UUID
) -> None:
    from app.shared.idempotency import IdempotencyRecord

    record = IdempotencyRecord(
        project_id=project_id, key="key-1", request_digest="digest-1", response={"ok": True}
    )
    await store.idempotency.put(record)

    assert await store.idempotency.get(project_id, "key-1") == record
    assert await store.idempotency.get(uuid.uuid4(), "key-1") is None

    await store.idempotency.put(record)  # identical replay is a no-op
    with pytest.raises(Conflict) as excinfo:
        await store.idempotency.put(
            IdempotencyRecord(
                project_id=project_id, key="key-1", request_digest="other", response={}
            )
        )
    assert excinfo.value.code == "idempotency_conflict"


async def test_caught_conflict_inside_run_once_keeps_the_transaction_usable(
    store: PostgresStore, project_id: uuid.UUID, make_work: Callable[..., Work]
) -> None:
    from app.shared.idempotency import IdempotencyRecord

    existing = await store.works.create(make_work())

    async def action() -> dict[str, object]:
        with pytest.raises(Conflict):
            await store.works.create(existing)
        survivor = await store.works.create(make_work())
        return {"survivor": str(survivor.id)}

    record = IdempotencyRecord(
        project_id=project_id, key="savepoint-key", request_digest="digest", response={}
    )
    response = await store.idempotency.run_once(record, action)

    survivor_id = uuid.UUID(str(response["survivor"]))
    assert await store.works.get(project_id, survivor_id) is not None
