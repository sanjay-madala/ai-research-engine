"""Shared FastAPI dependencies: dev auth, store access, idempotency.

Owned by the orchestrator. Dev auth reads X-Actor/X-Role headers (ruling R4);
real login is deferred.
"""

from __future__ import annotations

from fastapi import Header, Request

from app.domain.errors import Forbidden
from app.domain.types import Role
from app.store.base import Store


def get_actor(x_actor: str | None = Header(default=None)) -> str:
    if not x_actor:
        raise Forbidden("missing_actor", "X-Actor header is required", field="X-Actor")
    return x_actor


def get_role(x_role: str | None = Header(default=None)) -> Role:
    if not x_role:
        raise Forbidden("missing_role", "X-Role header is required", field="X-Role")
    try:
        return Role(x_role)
    except ValueError as exc:
        raise Forbidden("invalid_role", f"unknown role '{x_role}'", field="X-Role") from exc


def require_role(role: Role, allowed: frozenset[Role]) -> None:
    if role not in allowed:
        raise Forbidden("role_denied", f"role '{role.value}' may not perform this action")


def get_store(request: Request) -> Store:
    store: Store | None = getattr(request.app.state, "store", None)
    if store is None:
        raise RuntimeError("app.state.store is not configured")
    return store


def get_idempotency_key(idempotency_key: str | None = Header(default=None)) -> str:
    if not idempotency_key:
        raise Forbidden("missing_idempotency_key", "Idempotency-Key header is required", field="Idempotency-Key")
    return idempotency_key


def get_expected_revision(if_match_revision: int | None = Header(default=None)) -> int:
    if if_match_revision is None:
        raise Forbidden("missing_revision", "If-Match-Revision header is required", field="If-Match-Revision")
    return if_match_revision
