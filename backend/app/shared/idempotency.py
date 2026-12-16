"""Idempotency contract (spec sections 14.1 and 15).

Every mutation takes an idempotency key, scoped to its project. Replaying the
same key returns the stored response and performs no duplicate side effects;
the same key with a different request digest is a conflict. `run_once` is the
only supported execution path for mutations: it guarantees at most one
execution per (project, key) even under concurrency.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class IdempotencyRecord:
    project_id: uuid.UUID
    key: str
    request_digest: str
    response: dict[str, object]


def canonical_request_digest(payload: object) -> str:
    """One canonicalization for every route (sorted keys, compact separators)."""
    data = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode()
    return hashlib.sha256(data).hexdigest()


Action = Callable[[], Awaitable[dict[str, object]]]


class IdempotencyStore(Protocol):
    async def get(self, project_id: uuid.UUID, key: str) -> IdempotencyRecord | None: ...

    async def put(self, record: IdempotencyRecord) -> None: ...

    async def run_once(
        self, record: IdempotencyRecord, action: Action
    ) -> dict[str, object]: ...
