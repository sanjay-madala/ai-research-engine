"""project-scoped idempotency records

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-16

Ruling R11: the idempotency key is scoped to its project, and a record may be
reserved with a NULL response while the owning request is in flight.

Idempotency records are an ephemeral request cache and cannot be attributed to
a project retroactively, so existing rows are discarded rather than guessed at.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("idempotency_records", sa.Column("project_id", sa.UUID(), nullable=True))
    op.execute("DELETE FROM idempotency_records")
    op.alter_column("idempotency_records", "project_id", nullable=False)
    op.drop_constraint("idempotency_records_pkey", "idempotency_records", type_="primary")
    op.create_primary_key(
        "pk_idempotency_records", "idempotency_records", ["project_id", "key"]
    )
    op.alter_column(
        "idempotency_records",
        "response",
        existing_type=postgresql.JSONB(astext_type=sa.Text()),
        nullable=True,
    )


def downgrade() -> None:
    op.execute("DELETE FROM idempotency_records")
    op.alter_column(
        "idempotency_records",
        "response",
        existing_type=postgresql.JSONB(astext_type=sa.Text()),
        nullable=False,
    )
    op.drop_constraint("pk_idempotency_records", "idempotency_records", type_="primary")
    op.create_primary_key("idempotency_records_pkey", "idempotency_records", ["key"])
    op.drop_column("idempotency_records", "project_id")
