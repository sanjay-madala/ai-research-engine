"""SQLAlchemy 2.0 models for SecondLook records (ruling R8).

Each record table stores the frozen Pydantic record as a JSONB payload plus
indexed envelope columns. Unique identity keys (version identity, ledger
reservation, idempotency key) are real columns so the database enforces them.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import DateTime, Integer, Numeric, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from app.domain.types import (
    Candidate,
    Claim,
    Criticism,
    EvidenceSpan,
    Finding,
    Mechanism,
    MutableRecord,
    Protocol,
    Relation,
    Run,
    SearchLog,
    Snapshot,
    Submission,
    Version,
    Work,
)


class Base(DeclarativeBase):
    pass


class RecordRow(Base):
    """Envelope shared by every mutable record (spec section 6.1)."""

    __abstract__ = True

    id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    project_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), nullable=False, index=True
    )
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    actor: Mapped[str] = mapped_column(String(200), nullable=False)
    provenance: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)


class WorkRow(RecordRow):
    __tablename__ = "works"


class VersionRow(RecordRow):
    __tablename__ = "versions"

    source: Mapped[str] = mapped_column(String(100), nullable=False)
    external_id: Mapped[str] = mapped_column(String(300), nullable=False)
    source_revision: Mapped[str] = mapped_column(String(200), nullable=False)

    __table_args__ = (
        UniqueConstraint(
            "source",
            "external_id",
            "source_revision",
            name="uq_versions_source_external_id_source_revision",
        ),
    )


class SubmissionRow(RecordRow):
    __tablename__ = "submissions"


class EvidenceSpanRow(RecordRow):
    __tablename__ = "evidence_spans"


class ClaimRow(RecordRow):
    __tablename__ = "claims"


class MechanismRow(RecordRow):
    __tablename__ = "mechanisms"


class CriticismRow(RecordRow):
    __tablename__ = "criticisms"


class RelationRow(RecordRow):
    __tablename__ = "relations"


class SnapshotRow(RecordRow):
    __tablename__ = "snapshots"


class CandidateRow(RecordRow):
    __tablename__ = "candidates"


class SearchLogRow(RecordRow):
    __tablename__ = "search_logs"


class ProtocolRow(RecordRow):
    __tablename__ = "protocols"


class RunRow(RecordRow):
    __tablename__ = "runs"


class FindingRow(RecordRow):
    __tablename__ = "findings"


class AuditEventRow(RecordRow):
    """Append-only audit trail; a database trigger rejects updates/deletes."""

    __tablename__ = "audit_events"

    entity_type: Mapped[str] = mapped_column(String(100), nullable=False)
    entity_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), nullable=False, index=True
    )
    prior_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    operation: Mapped[str] = mapped_column(String(100), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    correlation_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False)


class LedgerBudgetRow(Base):
    __tablename__ = "ledger_budgets"

    project_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    ceiling_usd: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False)


class LedgerReservationRow(Base):
    __tablename__ = "ledger_reservations"

    reservation_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    project_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), nullable=False, index=True
    )
    currency: Mapped[str] = mapped_column(String(16), nullable=False)
    resource: Mapped[str] = mapped_column(String(100), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 6), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    entry: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    actual_cost: Mapped[Decimal | None] = mapped_column(Numeric(18, 6), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class IdempotencyRecordRow(Base):
    """Project-scoped idempotency records (ruling R11).

    ``response`` stays NULL while the owning request is in flight inside its
    transaction; readers only ever see completed records.
    """

    __tablename__ = "idempotency_records"

    project_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True)
    key: Mapped[str] = mapped_column(Text, primary_key=True)
    request_digest: Mapped[str] = mapped_column(Text, nullable=False)
    response: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


RECORD_TYPES: dict[str, tuple[type[RecordRow], type[MutableRecord]]] = {
    "works": (WorkRow, Work),
    "versions": (VersionRow, Version),
    "submissions": (SubmissionRow, Submission),
    "evidence_spans": (EvidenceSpanRow, EvidenceSpan),
    "claims": (ClaimRow, Claim),
    "mechanisms": (MechanismRow, Mechanism),
    "criticisms": (CriticismRow, Criticism),
    "relations": (RelationRow, Relation),
    "snapshots": (SnapshotRow, Snapshot),
    "candidates": (CandidateRow, Candidate),
    "search_logs": (SearchLogRow, SearchLog),
    "protocols": (ProtocolRow, Protocol),
    "runs": (RunRow, Run),
    "findings": (FindingRow, Finding),
}
