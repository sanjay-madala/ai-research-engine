"""Durable PostgreSQL implementation of the frozen store interfaces.

Design follows ruling R8: records live as JSONB payloads with indexed envelope
columns. Reads are always project-scoped, updates are optimistic (row lock plus
expected revision) and every update appends an audit event in the same
transaction. The ledger keeps reservations in rows so a row lock makes the
ceiling check atomic.
"""

from __future__ import annotations

import base64
import json
import tempfile
import uuid
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, cast

from sqlalchemy import Table, and_, func, or_, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.domain.errors import (
    BudgetConflict,
    Conflict,
    InvalidScientificInput,
    RevisionConflict,
)
from app.domain.types import (
    AuditEvent,
    LedgerEntry,
    MutableRecord,
    Snapshot,
    Version,
    utc_now,
)
from app.shared.idempotency import Action, IdempotencyRecord
from app.store.artifacts import LocalFileArtifactStore
from app.store.base import ArtifactStore
from app.store.models import (
    RECORD_TYPES,
    AuditEventRow,
    IdempotencyRecordRow,
    LedgerBudgetRow,
    LedgerReservationRow,
)

SessionFactory = async_sessionmaker[AsyncSession]

AUDIT_TABLE: Table = cast(Table, AuditEventRow.__table__)

_RESERVATION_ACTIVE = "active"
_RESERVATION_SETTLED = "settled"
_RESERVATION_RELEASED = "released"

_REQUEST_CORRELATION: ContextVar[uuid.UUID | None] = ContextVar(
    "request_correlation", default=None
)

_CURRENT_SESSION: ContextVar[AsyncSession | None] = ContextVar(
    "store_current_session", default=None
)


def current_correlation_id() -> uuid.UUID | None:
    return _REQUEST_CORRELATION.get()


@contextmanager
def correlation_scope(correlation_id: uuid.UUID) -> Iterator[None]:
    """Attribute audit events written in this context to one request."""
    token = _REQUEST_CORRELATION.set(correlation_id)
    try:
        yield
    finally:
        _REQUEST_CORRELATION.reset(token)


def _envelope_values(record: MutableRecord) -> dict[str, Any]:
    return {
        "id": record.id,
        "project_id": record.project_id,
        "revision": record.revision,
        "created_at": record.created_at,
        "updated_at": record.updated_at,
        "actor": record.actor,
        "provenance": record.provenance.model_dump(mode="json"),
        "payload": record.model_dump(mode="json"),
    }


def encode_cursor(created_at: datetime, record_id: uuid.UUID) -> str:
    raw = json.dumps([created_at.isoformat(), str(record_id)])
    return base64.urlsafe_b64encode(raw.encode("utf-8")).decode("ascii")


def decode_cursor(cursor: str) -> tuple[datetime, uuid.UUID]:
    try:
        raw = base64.urlsafe_b64decode(cursor.encode("ascii")).decode("utf-8")
        created_at_raw, record_id_raw = json.loads(raw)
        return datetime.fromisoformat(str(created_at_raw)), uuid.UUID(str(record_id_raw))
    except (ValueError, TypeError) as exc:
        raise InvalidScientificInput(
            "invalid_cursor", "cursor is malformed", field="cursor"
        ) from exc


async def _insert_audit(session: AsyncSession, event: AuditEvent) -> None:
    values = _envelope_values(event)
    values.update(
        {
            "entity_type": event.entity_type,
            "entity_id": event.entity_id,
            "prior_revision": event.prior_revision,
            "operation": event.operation,
            "reason": event.reason,
            "correlation_id": event.correlation_id,
        }
    )
    await session.execute(AUDIT_TABLE.insert().values(**values))


class PostgresRepository[T: MutableRecord]:
    """Repository[Record] over one JSONB record table."""

    def __init__(
        self,
        session_factory: SessionFactory,
        table: Table,
        model_cls: type[T],
        entity_type: str,
        *,
        extra_columns: Callable[[T], Mapping[str, Any]] | None = None,
        update_guard: Callable[[T, T], None] | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._table = table
        self._model_cls = model_cls
        self._entity_type = entity_type
        self._extra_columns = extra_columns
        self._update_guard = update_guard

    def _insert_values(self, record: T) -> dict[str, Any]:
        values = _envelope_values(record)
        if self._extra_columns is not None:
            values.update(self._extra_columns(record))
        return values

    def _update_values(self, record: T) -> dict[str, Any]:
        values: dict[str, Any] = {
            "revision": record.revision,
            "updated_at": record.updated_at,
            "actor": record.actor,
            "provenance": record.provenance.model_dump(mode="json"),
            "payload": record.model_dump(mode="json"),
        }
        if self._extra_columns is not None:
            values.update(self._extra_columns(record))
        return values

    async def create(self, record: T) -> T:
        ambient = _CURRENT_SESSION.get()
        if ambient is not None:
            return await self.create_in_session(ambient, record)
        async with self._session_factory() as session:
            try:
                await self.create_in_session(session, record)
                await session.commit()
            except BaseException:
                await session.rollback()
                raise
        return record

    async def create_in_session(self, session: AsyncSession, record: T) -> T:
        """Insert inside a caller-owned transaction (no commit).

        The insert runs in a savepoint so a unique-key failure can be caught as
        ``Conflict`` without poisoning the surrounding transaction (e.g. the
        ambient transaction opened by ``run_once``).
        """
        try:
            async with session.begin_nested():
                await session.execute(
                    self._table.insert().values(**self._insert_values(record))
                )
        except IntegrityError as exc:
            raise Conflict(
                "duplicate_record",
                f"{self._entity_type} {record.id} already exists or violates a unique key",
            ) from exc
        return record

    async def get(self, project_id: uuid.UUID, record_id: uuid.UUID) -> T | None:
        ambient = _CURRENT_SESSION.get()
        if ambient is not None:
            return await self.get_in_session(ambient, project_id, record_id)
        async with self._session_factory() as session:
            return await self.get_in_session(session, project_id, record_id)

    async def get_in_session(
        self, session: AsyncSession, project_id: uuid.UUID, record_id: uuid.UUID
    ) -> T | None:
        statement = select(self._table.c.payload).where(
            self._table.c.id == record_id,
            self._table.c.project_id == project_id,
        )
        payload = (await session.execute(statement)).scalar_one_or_none()
        if payload is None:
            return None
        return self._model_cls.model_validate(payload)

    async def update(self, record: T, expected_revision: int) -> T:
        ambient = _CURRENT_SESSION.get()
        if ambient is not None:
            return await self.update_in_session(ambient, record, expected_revision)
        async with self._session_factory() as session, session.begin():
            return await self.update_in_session(session, record, expected_revision)

    async def update_in_session(
        self, session: AsyncSession, record: T, expected_revision: int
    ) -> T:
        row = (
            await session.execute(
                select(self._table.c.payload, self._table.c.revision)
                .where(
                    self._table.c.id == record.id,
                    self._table.c.project_id == record.project_id,
                )
                .with_for_update()
            )
        ).first()
        if row is None:
            raise Conflict("not_found", f"{self._entity_type} {record.id} does not exist")
        current = self._model_cls.model_validate(row.payload)
        if row.revision != expected_revision:
            raise RevisionConflict(self._entity_type, expected_revision, row.revision)
        # Envelope columns are indexed copies of the payload (R8): pin
        # created_at so column and payload can never diverge.
        pinned: T = record.model_copy(update={"created_at": current.created_at})
        if self._update_guard is not None:
            self._update_guard(current, pinned)
        if pinned.revision != expected_revision + 1:
            raise Conflict(
                "invalid_revision",
                "update must advance revision by one",
                field="revision",
            )
        await session.execute(
            self._table.update()
            .where(
                self._table.c.id == pinned.id,
                self._table.c.project_id == pinned.project_id,
            )
            .values(**self._update_values(pinned))
        )
        await _insert_audit(
            session,
            AuditEvent(
                project_id=pinned.project_id,
                actor=pinned.actor,
                provenance=pinned.provenance,
                entity_type=self._entity_type,
                entity_id=pinned.id,
                prior_revision=expected_revision,
                operation="update",
                reason=f"{self._entity_type.lower()}.update",
                correlation_id=current_correlation_id() or uuid.uuid4(),
            ),
        )
        return pinned

    async def list_in_session(
        self,
        session: AsyncSession,
        project_id: uuid.UUID,
        cursor: str | None = None,
        limit: int = 50,
    ) -> tuple[list[T], str | None]:
        """Page inside a caller-owned session, for a consistent multi-read cut."""
        if limit < 1:
            raise InvalidScientificInput("invalid_limit", "limit must be positive", field="limit")
        statement = select(
            self._table.c.payload, self._table.c.created_at, self._table.c.id
        ).where(self._table.c.project_id == project_id)
        if cursor is not None:
            created_at, record_id = decode_cursor(cursor)
            statement = statement.where(
                or_(
                    self._table.c.created_at > created_at,
                    and_(
                        self._table.c.created_at == created_at,
                        self._table.c.id > record_id,
                    ),
                )
            )
        statement = statement.order_by(
            self._table.c.created_at, self._table.c.id
        ).limit(limit + 1)

        rows = (await session.execute(statement)).all()

        page = rows[:limit]
        has_more = len(rows) > limit
        next_cursor = encode_cursor(page[-1].created_at, page[-1].id) if has_more else None
        return [self._model_cls.model_validate(row.payload) for row in page], next_cursor

    async def list(
        self, project_id: uuid.UUID, cursor: str | None = None, limit: int = 50
    ) -> tuple[list[T], str | None]:
        ambient = _CURRENT_SESSION.get()
        if ambient is not None:
            return await self.list_in_session(ambient, project_id, cursor, limit)
        async with self._session_factory() as session:
            return await self.list_in_session(session, project_id, cursor, limit)


class PostgresAuditLog:
    def __init__(self, session_factory: SessionFactory) -> None:
        self._session_factory = session_factory

    async def append(self, event: AuditEvent) -> AuditEvent:
        ambient = _CURRENT_SESSION.get()
        if ambient is not None:
            await _insert_audit(ambient, event)
            return event
        async with self._session_factory() as session:
            await _insert_audit(session, event)
            await session.commit()
        return event

    async def list_for(self, project_id: uuid.UUID, entity_id: uuid.UUID) -> list[AuditEvent]:
        statement = (
            select(AUDIT_TABLE.c.payload)
            .where(
                AUDIT_TABLE.c.project_id == project_id,
                AUDIT_TABLE.c.entity_id == entity_id,
            )
            .order_by(AUDIT_TABLE.c.created_at, AUDIT_TABLE.c.id)
        )
        async with self._session_factory() as session:
            payloads = (await session.execute(statement)).scalars().all()
        return [AuditEvent.model_validate(payload) for payload in payloads]


def _reservation_amount(entry: LedgerEntry) -> Decimal:
    try:
        rate = Decimal(entry.rate_version.split("=")[-1])
    except InvalidOperation as exc:
        raise InvalidScientificInput(
            "invalid_rate",
            f"rate_version '{entry.rate_version}' does not carry a numeric rate",
            field="rate_version",
        ) from exc
    return Decimal(str(entry.quantity)) * rate


class PostgresLedger:
    """available = ceiling - settled - active reservations (spec section 16.1)."""

    def __init__(self, session_factory: SessionFactory, ceiling_usd: float = 10_000.0) -> None:
        self._session_factory = session_factory
        self._default_ceiling = Decimal(str(ceiling_usd))

    async def set_ceiling(self, project_id: uuid.UUID, ceiling_usd: float) -> None:
        ceiling = Decimal(str(ceiling_usd))
        async with self._session_factory() as session:
            await session.execute(
                pg_insert(LedgerBudgetRow)
                .values(project_id=project_id, ceiling_usd=ceiling)
                .on_conflict_do_update(
                    index_elements=["project_id"], set_={"ceiling_usd": ceiling}
                )
            )
            await session.commit()

    async def _committed(self, session: AsyncSession, project_id: uuid.UUID) -> Decimal:
        active = (
            await session.execute(
                select(func.coalesce(func.sum(LedgerReservationRow.amount), 0)).where(
                    LedgerReservationRow.project_id == project_id,
                    LedgerReservationRow.status == _RESERVATION_ACTIVE,
                )
            )
        ).scalar_one()
        settled = (
            await session.execute(
                select(func.coalesce(func.sum(LedgerReservationRow.actual_cost), 0)).where(
                    LedgerReservationRow.project_id == project_id,
                    LedgerReservationRow.status == _RESERVATION_SETTLED,
                )
            )
        ).scalar_one()
        return Decimal(str(active)) + Decimal(str(settled))

    async def reserve(self, entry: LedgerEntry) -> LedgerEntry:
        amount = _reservation_amount(entry)
        async with self._session_factory() as session, session.begin():
            await session.execute(
                pg_insert(LedgerBudgetRow)
                .values(project_id=entry.project_id, ceiling_usd=self._default_ceiling)
                .on_conflict_do_nothing(index_elements=["project_id"])
            )
            ceiling = (
                await session.execute(
                    select(LedgerBudgetRow.ceiling_usd)
                    .where(LedgerBudgetRow.project_id == entry.project_id)
                    .with_for_update()
                )
            ).scalar_one()
            committed = await self._committed(session, entry.project_id)
            if Decimal(str(ceiling)) - committed < amount:
                raise BudgetConflict()
            try:
                await session.execute(
                    pg_insert(LedgerReservationRow).values(
                        reservation_id=entry.reservation_id,
                        project_id=entry.project_id,
                        currency=entry.currency,
                        resource=entry.resource,
                        amount=amount,
                        status=_RESERVATION_ACTIVE,
                        entry=entry.model_dump(mode="json"),
                        actual_cost=None,
                        created_at=entry.created_at,
                        updated_at=entry.updated_at,
                    )
                )
            except IntegrityError as exc:
                raise Conflict(
                    "duplicate_reservation",
                    f"reservation {entry.reservation_id} already exists",
                    field="reservation_id",
                ) from exc
        return entry

    async def settle(self, reservation_id: uuid.UUID, actual_cost: float) -> LedgerEntry:
        async with self._session_factory() as session, session.begin():
            row = (
                await session.execute(
                    select(LedgerReservationRow)
                    .where(LedgerReservationRow.reservation_id == reservation_id)
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if row is None:
                raise Conflict(
                    "not_found",
                    f"reservation {reservation_id} does not exist",
                    field="reservation_id",
                )
            if row.status != _RESERVATION_ACTIVE:
                raise Conflict(
                    "reservation_not_active",
                    f"reservation {reservation_id} is {row.status}",
                    field="reservation_id",
                )
            actual = Decimal(str(actual_cost))
            # Lock the budget row exactly like reserve so the ceiling check
            # below cannot interleave with another reservation.
            await session.execute(
                pg_insert(LedgerBudgetRow)
                .values(project_id=row.project_id, ceiling_usd=self._default_ceiling)
                .on_conflict_do_nothing(index_elements=["project_id"])
            )
            ceiling = (
                await session.execute(
                    select(LedgerBudgetRow.ceiling_usd)
                    .where(LedgerBudgetRow.project_id == row.project_id)
                    .with_for_update()
                )
            ).scalar_one()
            committed = await self._committed(session, row.project_id)
            # `committed` still counts this reservation at its reserved
            # amount; settlement replaces that with the measured cost.
            if Decimal(str(ceiling)) - (committed - Decimal(str(row.amount))) < actual:
                raise BudgetConflict()
            row.status = _RESERVATION_SETTLED
            row.actual_cost = actual
            row.updated_at = utc_now()
            entry = LedgerEntry.model_validate(row.entry)
        return entry.model_copy(update={"actual_cost": actual_cost})

    async def release(self, reservation_id: uuid.UUID) -> None:
        async with self._session_factory() as session, session.begin():
            row = (
                await session.execute(
                    select(LedgerReservationRow)
                    .where(LedgerReservationRow.reservation_id == reservation_id)
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if row is None or row.status != _RESERVATION_ACTIVE:
                return
            # Same lock order as reserve/settle so releases serialize with
            # ceiling decisions too.
            await session.execute(
                pg_insert(LedgerBudgetRow)
                .values(project_id=row.project_id, ceiling_usd=self._default_ceiling)
                .on_conflict_do_nothing(index_elements=["project_id"])
            )
            await session.execute(
                select(LedgerBudgetRow.ceiling_usd)
                .where(LedgerBudgetRow.project_id == row.project_id)
                .with_for_update()
            )
            row.status = _RESERVATION_RELEASED
            row.updated_at = utc_now()

    async def available(self, project_id: uuid.UUID) -> float:
        async with self._session_factory() as session:
            ceiling = (
                await session.execute(
                    select(LedgerBudgetRow.ceiling_usd).where(
                        LedgerBudgetRow.project_id == project_id
                    )
                )
            ).scalar_one_or_none()
            ceiling_value = (
                Decimal(str(ceiling)) if ceiling is not None else self._default_ceiling
            )
            committed = await self._committed(session, project_id)
        return float(ceiling_value - committed)


class PostgresIdempotency:
    """Durable, project-scoped idempotency (ruling R11).

    ``get``/``put`` implement the frozen async contract. ``run_once`` is the
    atomic variant used by routes: the key is reserved first inside one
    repeatable-read transaction that also runs the side effect and stores the
    response, so concurrent replays can neither duplicate the effect nor observe
    a half-written response.
    """

    def __init__(self, session_factory: SessionFactory) -> None:
        self._session_factory = session_factory

    async def get(self, project_id: uuid.UUID, key: str) -> IdempotencyRecord | None:
        async with self._session_factory() as session:
            row = (
                await session.execute(
                    select(
                        IdempotencyRecordRow.request_digest, IdempotencyRecordRow.response
                    ).where(
                        IdempotencyRecordRow.project_id == project_id,
                        IdempotencyRecordRow.key == key,
                        IdempotencyRecordRow.response.is_not(None),
                    )
                )
            ).first()
        if row is None:
            return None
        return IdempotencyRecord(
            project_id=project_id,
            key=key,
            request_digest=row.request_digest,
            response=row.response,
        )

    async def put(self, record: IdempotencyRecord) -> None:
        async with self._session_factory() as session, session.begin():
            inserted = (
                await session.execute(
                    pg_insert(IdempotencyRecordRow)
                    .values(
                        project_id=record.project_id,
                        key=record.key,
                        request_digest=record.request_digest,
                        response=record.response,
                        created_at=utc_now(),
                    )
                    .on_conflict_do_nothing(index_elements=["project_id", "key"])
                    .returning(IdempotencyRecordRow.key)
                )
            ).first()
            if inserted is not None:
                return
            existing_digest = (
                await session.execute(
                    select(IdempotencyRecordRow.request_digest).where(
                        IdempotencyRecordRow.project_id == record.project_id,
                        IdempotencyRecordRow.key == record.key,
                    )
                )
            ).scalar_one_or_none()
            if existing_digest is not None and existing_digest != record.request_digest:
                raise Conflict(
                    "idempotency_conflict",
                    "Idempotency-Key was reused with a different request",
                    field="Idempotency-Key",
                )

    async def run_once(
        self, record: IdempotencyRecord, action: Action
    ) -> dict[str, object]:
        """Run ``action`` exactly once per (project, key) and return its response.

        The key is reserved first inside a REPEATABLE READ transaction; store
        calls made by ``action`` join that same transaction (see
        ``_CURRENT_SESSION``), so the side effects and the stored response
        commit or roll back together.
        """
        for _attempt in range(3):
            try:
                async with self._session_factory() as session, session.begin():
                    await session.execute(
                        text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
                    )
                    inserted = (
                        await session.execute(
                            pg_insert(IdempotencyRecordRow)
                            .values(
                                project_id=record.project_id,
                                key=record.key,
                                request_digest=record.request_digest,
                                response=None,
                                created_at=utc_now(),
                            )
                            .on_conflict_do_nothing(index_elements=["project_id", "key"])
                            .returning(IdempotencyRecordRow.key)
                        )
                    ).first()
                    if inserted is not None:
                        token = _CURRENT_SESSION.set(session)
                        try:
                            response = await action()
                        finally:
                            _CURRENT_SESSION.reset(token)
                        await session.execute(
                            update(IdempotencyRecordRow)
                            .where(
                                IdempotencyRecordRow.project_id == record.project_id,
                                IdempotencyRecordRow.key == record.key,
                            )
                            .values(response=response)
                        )
                        return response
            except DBAPIError as exc:
                if not _is_serialization_failure(exc):
                    raise
                # A concurrent request committed the key after our snapshot;
                # retry: the next pass either inserts or reads its outcome.
                continue

            # Another request owns the key. Its transaction has committed (the
            # conflicting insert waited for it), so read the stored outcome in
            # a fresh transaction where the row is visible.
            stored = await self.get(record.project_id, record.key)
            if stored is None:
                continue
            if stored.request_digest != record.request_digest:
                raise Conflict(
                    "idempotency_conflict",
                    "Idempotency-Key was reused with a different request",
                    field="Idempotency-Key",
                )
            return stored.response
        raise Conflict(
            "idempotency_contended",
            "could not reserve the Idempotency-Key, retry the request",
            field="Idempotency-Key",
        )


def _is_serialization_failure(exc: DBAPIError) -> bool:
    original = exc.orig
    sqlstate = getattr(original, "sqlstate", None) or getattr(
        getattr(original, "__cause__", None), "sqlstate", None
    )
    return sqlstate == "40001" or "could not serialize access" in str(exc).lower()


def _version_identity(version: Version) -> Mapping[str, Any]:
    return {
        "source": version.source,
        "external_id": version.external_id,
        "source_revision": version.source_revision,
    }


def _sealed_snapshot_guard(current: Snapshot, new: Snapshot) -> None:
    if current.sealed_at is not None:
        raise Conflict(
            "snapshot_sealed",
            f"snapshot {current.id} is sealed and immutable",
            field="sealed_at",
        )


class PostgresStore:
    """The Store protocol backed by the slice database."""

    def __init__(
        self,
        session_factory: SessionFactory,
        artifacts: ArtifactStore | None = None,
        ceiling_usd: float = 10_000.0,
        engine: AsyncEngine | None = None,
    ) -> None:
        self._engine = engine
        repositories: dict[str, PostgresRepository[Any]] = {}
        for name, (row_class, model_class) in RECORD_TYPES.items():
            extra_columns = _version_identity if name == "versions" else None
            update_guard = _sealed_snapshot_guard if name == "snapshots" else None
            repositories[name] = PostgresRepository(
                session_factory,
                cast(Table, row_class.__table__),
                model_class,
                model_class.__name__,
                extra_columns=extra_columns,
                update_guard=update_guard,
            )

        self.works = repositories["works"]
        self.versions = repositories["versions"]
        self.submissions = repositories["submissions"]
        self.evidence_spans = repositories["evidence_spans"]
        self.claims = repositories["claims"]
        self.mechanisms = repositories["mechanisms"]
        self.criticisms = repositories["criticisms"]
        self.relations = repositories["relations"]
        self.snapshots = repositories["snapshots"]
        self.candidates = repositories["candidates"]
        self.search_logs = repositories["search_logs"]
        self.protocols = repositories["protocols"]
        self.runs = repositories["runs"]
        self.findings = repositories["findings"]
        self.audit = PostgresAuditLog(session_factory)
        self.ledger = PostgresLedger(session_factory, ceiling_usd=ceiling_usd)
        self.idempotency = PostgresIdempotency(session_factory)
        self.artifacts = (
            artifacts
            if artifacts is not None
            else LocalFileArtifactStore(Path(tempfile.gettempdir()) / "secondlook-artifacts")
        )

    async def dispose(self) -> None:
        """Release the engine this store owns, if any."""
        if self._engine is not None:
            await self._engine.dispose()
