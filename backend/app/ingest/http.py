"""HTTP fetching contract for live sources (spec section 4.1).

Owned by the orchestrator. Implementations live in app/ingest/.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Protocol


@dataclass(frozen=True)
class RetryPolicy:
    attempts: int = 3
    base_delay_s: float = 1.0


@dataclass(frozen=True)
class RateLimit:
    requests_per_second: float
    burst: int = 1


@dataclass(frozen=True)
class FetchResponse:
    status: int
    headers: Mapping[str, str]
    body: bytes


class FetchError(Exception):
    def __init__(self, message: str, status: int | None = None, retryable: bool = False) -> None:
        super().__init__(message)
        self.status = status
        self.retryable = retryable


class PermissionDenied(FetchError):
    """401/403: stop immediately and report; never retry."""


class TransientFetchError(FetchError):
    """429/5xx/timeouts: retried up to the policy's attempts with backoff."""


class HttpFetcher(Protocol):
    def get(
        self,
        url: str,
        params: Mapping[str, str] | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> FetchResponse: ...


@dataclass(frozen=True)
class LiveSourceSettings:
    user_agent: str = "secondlook-research/0.1 (internal pilot)"
    openreview_token: str | None = field(default=None, repr=False)
    openreview_base_url: str = "https://api2.openreview.net"
    arxiv_base_url: str = "https://export.arxiv.org/api/query"
    openalex_base_url: str = "https://api.openalex.org"

    @classmethod
    def from_env(cls) -> LiveSourceSettings:
        return cls(
            user_agent=os.environ.get("SL_USER_AGENT", cls.user_agent),
            openreview_token=os.environ.get("OPENREVIEW_TOKEN"),
            openreview_base_url=os.environ.get("OPENREVIEW_BASE_URL", cls.openreview_base_url),
            arxiv_base_url=os.environ.get("ARXIV_BASE_URL", cls.arxiv_base_url),
            openalex_base_url=os.environ.get("OPENALEX_BASE_URL", cls.openalex_base_url),
        )
