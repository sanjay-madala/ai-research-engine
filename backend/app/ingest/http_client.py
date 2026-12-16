"""Concrete HTTP fetching for live sources (spec section 4.1).

``HttpxFetcher`` implements the frozen ``HttpFetcher`` contract with per-source
rate limits, retries for transient failures, an immediate stop on permission
denial, the configured user agent and the OpenReview bearer token. Live rights
are recorded per artefact from the source's public API terms; anything those
terms do not grant stays unknown and blocks the affected use.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping
from datetime import datetime
from typing import Protocol, runtime_checkable
from urllib.parse import urlparse

import httpx

from app.domain.types import RightsDecision, RightsUse, utc_now
from app.ingest.adapter import Checkpoint, CheckpointStore
from app.ingest.http import (
    FetchError,
    FetchResponse,
    LiveSourceSettings,
    PermissionDenied,
    RateLimit,
    RetryPolicy,
    TransientFetchError,
)
from app.ingest.retry import PermissionDeniedError as SourcePermissionDenied
from app.ingest.rights_matrix import RightsMatrix, aggregate_status
from app.shared.rights import RightsRecord

Sleep = Callable[[float], None]
Clock = Callable[[], float]

CHECKPOINT_USES: tuple[RightsUse, ...] = (
    RightsUse.METADATA_INDEXING,
    RightsUse.LOCAL_STORAGE,
)
"""The uses an import needs; the checkpoint reports their aggregate decision."""

PUBLIC_API_TERMS: Mapping[str, str] = {
    "arxiv": "arXiv API terms of use",
    "openreview": "OpenReview API terms of use",
    "openalex": "OpenAlex API terms of service",
    "hf_seed": "Hugging Face Hub terms of service",
}


def _host(url: str) -> str:
    parsed = urlparse(url)
    return (parsed.hostname or parsed.netloc).casefold()


@runtime_checkable
class SettingsProvider(Protocol):
    """A fetcher that carries the settings it was built with."""

    @property
    def settings(self) -> LiveSourceSettings: ...


def resolve_settings(
    settings: LiveSourceSettings | None, fetcher: object | None
) -> LiveSourceSettings:
    """One settings source: the explicit argument, the fetcher's, then the environment."""
    if settings is not None:
        return settings
    if fetcher is not None and isinstance(fetcher, SettingsProvider):
        return fetcher.settings
    return LiveSourceSettings.from_env()


def _retry_after(headers: Mapping[str, str]) -> float | None:
    """The source's Retry-After instruction in seconds, when it is one."""
    value = headers.get("Retry-After")
    if value is None:
        return None
    try:
        seconds = float(value)
    except ValueError:
        return None
    return seconds if seconds >= 0 else None


class PermissionDeniedError(PermissionDenied, SourcePermissionDenied):
    """The one permission-denied error: the HTTP contract class and a source error.

    A handler catching either ``app.ingest.http.PermissionDenied`` or
    ``app.ingest.retry.PermissionDeniedError`` catches it.
    """


class RateLimited(TransientFetchError):
    """A 429 that may carry the source's Retry-After instruction."""

    def __init__(self, message: str, *, status: int, retry_after: float | None) -> None:
        super().__init__(message, status=status, retryable=True)
        self.retry_after = retry_after


class TokenBucket:
    """Per-source request pacing with burst capacity and injectable time."""

    def __init__(
        self,
        limit: RateLimit,
        *,
        clock: Clock = time.monotonic,
        sleep: Sleep = time.sleep,
    ) -> None:
        if limit.requests_per_second <= 0:
            raise ValueError("rate limit needs a positive requests_per_second")
        self._rate = limit.requests_per_second
        self._capacity = float(max(limit.burst, 1))
        self._tokens = self._capacity
        self._clock = clock
        self._sleep = sleep
        self._updated = clock()

    def acquire(self) -> None:
        now = self._clock()
        self._tokens = min(self._capacity, self._tokens + (now - self._updated) * self._rate)
        self._updated = now
        if self._tokens < 1.0:
            self._sleep((1.0 - self._tokens) / self._rate)
            now = self._clock()
            self._tokens = min(self._capacity, self._tokens + (now - self._updated) * self._rate)
            self._updated = now
        self._tokens -= 1.0


class HttpxFetcher:
    """``HttpFetcher`` over httpx with per-source pacing and transient retries.

    Rate limits are keyed by URL host (the source). ``RetryPolicy.attempts`` is
    the total number of attempts: one initial request plus ``attempts - 1``
    retries with exponential backoff. Permission denials are never retried.
    """

    def __init__(
        self,
        settings: LiveSourceSettings | None = None,
        *,
        retry_policy: RetryPolicy | None = None,
        rate_limits: Mapping[str, RateLimit] | None = None,
        default_rate_limit: RateLimit | None = None,
        sleep: Sleep = time.sleep,
        clock: Clock = time.monotonic,
        client: httpx.Client | None = None,
    ) -> None:
        self._settings = settings if settings is not None else LiveSourceSettings.from_env()
        self._policy = retry_policy if retry_policy is not None else RetryPolicy()
        self._sleep = sleep
        self._owns_client = client is None
        self._client = (
            client
            if client is not None
            else httpx.Client(follow_redirects=True, timeout=30.0)
        )
        self._buckets = {
            source: TokenBucket(limit, clock=clock, sleep=sleep)
            for source, limit in (rate_limits or {}).items()
        }
        self._default_bucket = (
            TokenBucket(default_rate_limit, clock=clock, sleep=sleep)
            if default_rate_limit is not None
            else None
        )

    @property
    def settings(self) -> LiveSourceSettings:
        return self._settings

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def get(
        self,
        url: str,
        params: Mapping[str, str] | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> FetchResponse:
        bucket = self._buckets.get(_host(url), self._default_bucket)
        request_headers = {"User-Agent": self._settings.user_agent}
        if headers is not None:
            request_headers.update(headers)
        token = self._settings.openreview_token
        if token and _host(url) == _host(self._settings.openreview_base_url):
            request_headers.setdefault("Authorization", f"Bearer {token}")

        attempts = max(self._policy.attempts, 1)
        for attempt in range(1, attempts + 1):
            if bucket is not None:
                bucket.acquire()
            try:
                return self._get_once(url, params, request_headers)
            except TransientFetchError as exc:
                if attempt == attempts:
                    raise
                delay = (
                    exc.retry_after
                    if isinstance(exc, RateLimited) and exc.retry_after is not None
                    else self._policy.base_delay_s * float(2 ** (attempt - 1))
                )
                self._sleep(delay)
        raise AssertionError("unreachable: the retry loop always returns or raises")

    def _get_once(
        self,
        url: str,
        params: Mapping[str, str] | None,
        headers: Mapping[str, str],
    ) -> FetchResponse:
        try:
            response = self._client.get(url, params=params, headers=headers)
        except httpx.TimeoutException as exc:
            raise TransientFetchError(f"timeout fetching {url}: {exc}", retryable=True) from exc
        except httpx.TransportError as exc:
            raise TransientFetchError(
                f"transport error fetching {url}: {exc}", retryable=True
            ) from exc
        status = response.status_code
        if 200 <= status < 300:
            return FetchResponse(
                status=status, headers=dict(response.headers), body=response.content
            )
        if status in (401, 403):
            raise PermissionDenied(f"{status} from {url}: permission denied", status=status)
        if status == 429:
            raise RateLimited(
                f"{status} from {url}",
                status=status,
                retry_after=_retry_after(response.headers),
            )
        if status >= 500:
            raise TransientFetchError(f"{status} from {url}", status=status, retryable=True)
        raise FetchError(f"{status} from {url}", status=status)


def public_api_rights(
    source: str,
    *,
    terms: str | None = None,
    checked_at: datetime,
    responsible_role: str = "curator",
    allowed: tuple[RightsUse, ...] = (RightsUse.METADATA_INDEXING, RightsUse.LOCAL_STORAGE),
) -> tuple[RightsRecord, ...]:
    """Rights decisions implied by a source's public API terms.

    Public metadata may be indexed and stored locally; every other use is
    recorded as unknown so it blocks rather than being silently allowed.
    """
    terms_name = (
        terms if terms is not None else PUBLIC_API_TERMS.get(source, f"{source} public API terms")
    )
    basis = (
        f"{terms_name}; checked {checked_at.date().isoformat()}: public metadata may be "
        "indexed and stored locally, other uses are not granted"
    )
    return tuple(
        RightsRecord(
            use=use,
            decision=RightsDecision.ALLOWED if use in allowed else RightsDecision.UNKNOWN,
            basis=basis,
            checked_at=checked_at,
            responsible_role=responsible_role,
        )
        for use in RightsUse
    )


class LiveRightsRecorder:
    """Mixin: record per-artefact rights for a live source on its matrix."""

    source_name: str
    _rights: RightsMatrix | None
    _checkpoints: CheckpointStore
    _last_rights_artefact: str | None = None

    def record_live_rights(
        self,
        artefact_id: str,
        *,
        terms: str | None = None,
        checked_at: datetime | None = None,
    ) -> tuple[RightsRecord, ...]:
        matrix = self._rights if self._rights is not None else RightsMatrix()
        self._rights = matrix
        existing = {record.use for record in matrix.records(artefact_id)}
        for record in public_api_rights(
            self.source_name,
            terms=terms,
            checked_at=checked_at if checked_at is not None else utc_now(),
        ):
            if record.use not in existing:
                matrix.record(artefact_id, record)
        self._last_rights_artefact = artefact_id
        return matrix.records(artefact_id)

    def _with_live_rights(self, checkpoint: Checkpoint) -> Checkpoint:
        """Replace the source-level status with the decision recorded for the last artefact."""
        artefact_id = self._last_rights_artefact
        if self._rights is None or artefact_id is None:
            return checkpoint
        status = aggregate_status(self._rights.records(artefact_id), CHECKPOINT_USES)
        if status is checkpoint.rights_status:
            return checkpoint
        updated = checkpoint.model_copy(update={"rights_status": status})
        self._checkpoints.put(updated)
        return updated

    def rights_for(self, artefact_id: str) -> tuple[RightsRecord, ...]:
        if self._rights is None:
            return ()
        records = self._rights.records(artefact_id)
        return records if records else self._rights.records(self.source_name)
