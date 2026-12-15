"""Retry policy for source adapters (spec section 4.1).

Transient failures are retried up to three times with exponential backoff.
Permission denial stops immediately. The sleep function is injectable so tests
never wait.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TypeVar

T = TypeVar("T")


class SourceError(Exception):
    """Base class for failures reported by a source adapter."""

    retryable = False

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class TransientSourceError(SourceError):
    """A rate limit, timeout or 5xx: retry with backoff."""

    retryable = True

    def __init__(self, message: str = "transient upstream failure") -> None:
        super().__init__("transient_source_error", message)


class PermissionDeniedError(SourceError):
    """A 401/403 or licence denial: never retried."""

    def __init__(self, message: str = "permission denied by upstream") -> None:
        super().__init__("permission_denied", message)


class SourceIntegrityError(SourceError):
    """Bytes do not match the supplied digest: never retried."""

    def __init__(self, message: str) -> None:
        super().__init__("source_integrity_error", message)


class ManifestMismatchError(SourceError):
    """The payload disagrees with its manifest: never retried."""

    def __init__(self, message: str) -> None:
        super().__init__("manifest_mismatch", message)


class VersionUnavailableError(SourceError):
    """A requested revision does not exist upstream: never retried."""

    def __init__(self, message: str) -> None:
        super().__init__("version_unavailable", message)


@dataclass(frozen=True)
class RetryPolicy:
    max_retries: int = 3
    base_delay_seconds: float = 0.5

    def delay_for(self, retry_number: int) -> float:
        return self.base_delay_seconds * float(2 ** (retry_number - 1))


Sleep = Callable[[float], Awaitable[None]]


async def retry_async(
    operation: Callable[[], Awaitable[T]],
    *,
    policy: RetryPolicy | None = None,
    sleep: Sleep = asyncio.sleep,
) -> T:
    effective = policy or RetryPolicy()
    retries = 0
    while True:
        try:
            return await operation()
        except TransientSourceError:
            retries += 1
            if retries > effective.max_retries:
                raise
            await sleep(effective.delay_for(retries))
