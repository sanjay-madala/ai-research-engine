"""initial schema

Revision ID: 0001
Revises:
Create Date: 2026-12-16

Envelope tables for every frozen record (ruling R8), the version identity
unique key, the append-only audit trail, the ledger reservations and the
idempotency records.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _envelope_columns() -> list[sa.Column]:
    return [
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("actor", sa.String(length=200), nullable=False),
        sa.Column("provenance", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    ]


def _create_record_table(name: str) -> None:
    op.create_table(name, *_envelope_columns(), sa.PrimaryKeyConstraint("id"))
    op.create_index(op.f(f"ix_{name}_project_id"), name, ["project_id"], unique=False)


RECORD_TABLES = (
    "works",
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
)


def upgrade() -> None:
    for name in RECORD_TABLES:
        _create_record_table(name)

    op.create_table(
        "versions",
        sa.Column("source", sa.String(length=100), nullable=False),
        sa.Column("external_id", sa.String(length=300), nullable=False),
        sa.Column("source_revision", sa.String(length=200), nullable=False),
        *_envelope_columns(),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "source",
            "external_id",
            "source_revision",
            name="uq_versions_source_external_id_source_revision",
        ),
    )
    op.create_index(op.f("ix_versions_project_id"), "versions", ["project_id"], unique=False)

    op.create_table(
        "audit_events",
        sa.Column("entity_type", sa.String(length=100), nullable=False),
        sa.Column("entity_id", sa.UUID(), nullable=False),
        sa.Column("prior_revision", sa.Integer(), nullable=False),
        sa.Column("operation", sa.String(length=100), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("correlation_id", sa.UUID(), nullable=False),
        *_envelope_columns(),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_audit_events_entity_id"), "audit_events", ["entity_id"], unique=False
    )
    op.create_index(
        op.f("ix_audit_events_project_id"), "audit_events", ["project_id"], unique=False
    )
    op.execute(
        """
        CREATE FUNCTION audit_events_reject_mutation() RETURNS trigger AS $$
        BEGIN
            RAISE EXCEPTION 'audit_events is append-only';
        END;
        $$ LANGUAGE plpgsql
        """
    )
    op.execute(
        """
        CREATE TRIGGER audit_events_append_only
        BEFORE UPDATE OR DELETE ON audit_events
        FOR EACH ROW EXECUTE FUNCTION audit_events_reject_mutation()
        """
    )

    op.create_table(
        "ledger_budgets",
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("ceiling_usd", sa.Numeric(precision=18, scale=6), nullable=False),
        sa.PrimaryKeyConstraint("project_id"),
    )
    op.create_table(
        "ledger_reservations",
        sa.Column("reservation_id", sa.UUID(), nullable=False),
        sa.Column("project_id", sa.UUID(), nullable=False),
        sa.Column("currency", sa.String(length=16), nullable=False),
        sa.Column("resource", sa.String(length=100), nullable=False),
        sa.Column("amount", sa.Numeric(precision=18, scale=6), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("entry", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("actual_cost", sa.Numeric(precision=18, scale=6), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("reservation_id"),
    )
    op.create_index(
        op.f("ix_ledger_reservations_project_id"),
        "ledger_reservations",
        ["project_id"],
        unique=False,
    )
    op.create_table(
        "idempotency_records",
        sa.Column("key", sa.Text(), nullable=False),
        sa.Column("request_digest", sa.Text(), nullable=False),
        sa.Column("response", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("key"),
    )


def downgrade() -> None:
    op.drop_table("idempotency_records")
    op.drop_index(op.f("ix_ledger_reservations_project_id"), table_name="ledger_reservations")
    op.drop_table("ledger_reservations")
    op.drop_table("ledger_budgets")
    op.execute("DROP TRIGGER audit_events_append_only ON audit_events")
    op.drop_index(op.f("ix_audit_events_project_id"), table_name="audit_events")
    op.drop_index(op.f("ix_audit_events_entity_id"), table_name="audit_events")
    op.drop_table("audit_events")
    op.execute("DROP FUNCTION audit_events_reject_mutation()")
    op.drop_index(op.f("ix_versions_project_id"), table_name="versions")
    op.drop_table("versions")
    for name in reversed(RECORD_TABLES):
        op.drop_index(op.f(f"ix_{name}_project_id"), table_name=name)
        op.drop_table(name)
