"""Idempotency contract (spec sections 14.1 and 15).

Every mutation takes an idempotency key. Replaying the same key returns the
stored response and performs no duplicate side effects.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class IdempotencyRecord:
    key: str
    request_digest: str
    response: dict[str, object]


class IdempotencyStore(Protocol):
    def get(self, key: str) -> IdempotencyRecord | None: ...

    def put(self, record: IdempotencyRecord) -> None: ...
