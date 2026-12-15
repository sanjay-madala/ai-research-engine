"""Idempotency contract (spec sections 14.1 and 15).

Every mutation takes an idempotency key, scoped to its project. Replaying the
same key returns the stored response and performs no duplicate side effects;
the same key with a different request digest is a conflict.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class IdempotencyRecord:
    project_id: uuid.UUID
    key: str
    request_digest: str
    response: dict[str, object]


class IdempotencyStore(Protocol):
    async def get(self, project_id: uuid.UUID, key: str) -> IdempotencyRecord | None: ...

    async def put(self, record: IdempotencyRecord) -> None: ...
