from __future__ import annotations

from datetime import UTC, datetime

import httpx
import pytest
import respx

from app.domain.types import RightsDecision, RightsUse
from app.ingest.http import (
    FetchError,
    LiveSourceSettings,
    PermissionDenied,
    RateLimit,
    RetryPolicy,
    TransientFetchError,
)
from app.ingest.http_client import HttpxFetcher, public_api_rights, resolve_settings

ARXIV_URL = "https://export.arxiv.org/api/query"
OPENALEX_URL = "https://api.openalex.org/works"
OPENREVIEW_URL = "https://api2.openreview.net/notes"
NOW = datetime(2026, 12, 16, tzinfo=UTC)


def _settings(**overrides: object) -> LiveSourceSettings:
    return LiveSourceSettings(**overrides)  # type: ignore[arg-type]


def _fake_time() -> tuple[list[float], list[float], object, object]:
    now = [0.0]
    sleeps: list[float] = []

    def clock() -> float:
        return now[0]

    def sleep(delay: float) -> None:
        sleeps.append(delay)
        now[0] += delay

    return now, sleeps, clock, sleep


@respx.mock
def test_successful_get_returns_status_headers_and_body() -> None:
    route = respx.get(ARXIV_URL).mock(
        return_value=httpx.Response(200, headers={"ETag": "abc"}, content=b"<feed/>")
    )
    fetcher = HttpxFetcher(_settings())

    response = fetcher.get(ARXIV_URL, params={"id_list": "2401.01234v1"})

    assert response.status == 200
    assert response.body == b"<feed/>"
    assert response.headers["etag"] == "abc"
    assert route.calls[0].request.url.params["id_list"] == "2401.01234v1"


@respx.mock
def test_user_agent_comes_from_live_source_settings() -> None:
    route = respx.get(ARXIV_URL).mock(return_value=httpx.Response(200))
    fetcher = HttpxFetcher(_settings(user_agent="secondlook-test/9"))

    fetcher.get(ARXIV_URL)

    assert route.calls[0].request.headers["User-Agent"] == "secondlook-test/9"


@respx.mock
def test_explicit_headers_override_defaults() -> None:
    route = respx.get(ARXIV_URL).mock(return_value=httpx.Response(200))

    HttpxFetcher(_settings()).get(ARXIV_URL, headers={"User-Agent": "override/1"})

    assert route.calls[0].request.headers["User-Agent"] == "override/1"


@respx.mock
def test_openreview_bearer_token_is_attached_only_to_openreview() -> None:
    openreview = respx.get(OPENREVIEW_URL).mock(return_value=httpx.Response(200))
    arxiv = respx.get(ARXIV_URL).mock(return_value=httpx.Response(200))
    fetcher = HttpxFetcher(_settings(openreview_token="tok-123"))

    fetcher.get(OPENREVIEW_URL)
    fetcher.get(ARXIV_URL)

    assert openreview.calls[0].request.headers["Authorization"] == "Bearer tok-123"
    assert "Authorization" not in arxiv.calls[0].request.headers


@respx.mock
def test_no_bearer_token_without_configuration() -> None:
    route = respx.get(OPENREVIEW_URL).mock(return_value=httpx.Response(200))

    HttpxFetcher(_settings(openreview_token=None)).get(OPENREVIEW_URL)

    assert "Authorization" not in route.calls[0].request.headers


@respx.mock
def test_429_is_retried_with_exponential_backoff() -> None:
    sleeps: list[float] = []
    route = respx.get(ARXIV_URL).mock(
        side_effect=[
            httpx.Response(429),
            httpx.Response(429),
            httpx.Response(200, content=b"ok"),
        ]
    )
    fetcher = HttpxFetcher(
        _settings(),
        retry_policy=RetryPolicy(attempts=3, base_delay_s=0.5),
        sleep=sleeps.append,
    )

    response = fetcher.get(ARXIV_URL)

    assert response.body == b"ok"
    assert route.call_count == 3
    assert sleeps == [0.5, 1.0]


@respx.mock
def test_5xx_is_retried_and_then_reported_as_transient() -> None:
    sleeps: list[float] = []
    route = respx.get(ARXIV_URL).mock(return_value=httpx.Response(503))
    fetcher = HttpxFetcher(
        _settings(),
        retry_policy=RetryPolicy(attempts=2, base_delay_s=0.25),
        sleep=sleeps.append,
    )

    with pytest.raises(TransientFetchError):
        fetcher.get(ARXIV_URL)

    assert route.call_count == 2
    assert sleeps == [0.25]


@respx.mock
def test_timeout_is_retried() -> None:
    sleeps: list[float] = []
    route = respx.get(ARXIV_URL).mock(
        side_effect=[httpx.ReadTimeout("slow upstream"), httpx.Response(200, content=b"ok")]
    )
    fetcher = HttpxFetcher(_settings(), sleep=sleeps.append)

    response = fetcher.get(ARXIV_URL)

    assert response.body == b"ok"
    assert route.call_count == 2
    assert sleeps == [1.0]


@respx.mock
def test_403_stops_after_one_attempt() -> None:
    sleeps: list[float] = []
    route = respx.get(OPENREVIEW_URL).mock(
        return_value=httpx.Response(403, json={"message": "bot challenge"})
    )
    fetcher = HttpxFetcher(_settings(), sleep=sleeps.append)

    with pytest.raises(PermissionDenied):
        fetcher.get(OPENREVIEW_URL)

    assert route.call_count == 1
    assert sleeps == []


@respx.mock
def test_401_is_permission_denied_without_retry() -> None:
    route = respx.get(OPENREVIEW_URL).mock(return_value=httpx.Response(401))
    fetcher = HttpxFetcher(_settings())

    with pytest.raises(PermissionDenied):
        fetcher.get(OPENREVIEW_URL)

    assert route.call_count == 1


@respx.mock
def test_404_is_a_non_retryable_fetch_error() -> None:
    sleeps: list[float] = []
    route = respx.get(ARXIV_URL).mock(return_value=httpx.Response(404))
    fetcher = HttpxFetcher(_settings(), sleep=sleeps.append)

    with pytest.raises(FetchError) as excinfo:
        fetcher.get(ARXIV_URL)

    assert not isinstance(excinfo.value, TransientFetchError)
    assert excinfo.value.status == 404
    assert route.call_count == 1
    assert sleeps == []


def test_rate_limit_is_applied_per_source() -> None:
    _, sleeps, clock, sleep = _fake_time()
    with respx.mock:
        respx.get(ARXIV_URL).mock(return_value=httpx.Response(200))
        respx.get(OPENALEX_URL).mock(return_value=httpx.Response(200))
        fetcher = HttpxFetcher(
            _settings(),
            rate_limits={
                "export.arxiv.org": RateLimit(requests_per_second=2.0, burst=1),
                "api.openalex.org": RateLimit(requests_per_second=1.0, burst=1),
            },
            clock=clock,  # type: ignore[arg-type]
            sleep=sleep,  # type: ignore[arg-type]
        )

        fetcher.get(ARXIV_URL)
        fetcher.get(ARXIV_URL)
        fetcher.get(OPENALEX_URL)
        fetcher.get(OPENALEX_URL)

    assert sleeps == [0.5, 1.0]


def test_burst_is_honoured() -> None:
    _, sleeps, clock, sleep = _fake_time()
    with respx.mock:
        respx.get(ARXIV_URL).mock(return_value=httpx.Response(200))
        fetcher = HttpxFetcher(
            _settings(),
            rate_limits={"export.arxiv.org": RateLimit(requests_per_second=1.0, burst=2)},
            clock=clock,  # type: ignore[arg-type]
            sleep=sleep,  # type: ignore[arg-type]
        )

        fetcher.get(ARXIV_URL)
        fetcher.get(ARXIV_URL)
        fetcher.get(ARXIV_URL)

    assert sleeps == [1.0]


def test_zero_rate_is_rejected() -> None:
    with pytest.raises(ValueError):
        HttpxFetcher(_settings(), rate_limits={"export.arxiv.org": RateLimit(0.0)})


def test_public_api_rights_allow_metadata_and_block_everything_else() -> None:
    records = public_api_rights("arxiv", terms="arXiv API terms of use", checked_at=NOW)

    by_use = {record.use: record for record in records}
    assert by_use[RightsUse.METADATA_INDEXING].decision is RightsDecision.ALLOWED
    assert by_use[RightsUse.LOCAL_STORAGE].decision is RightsDecision.ALLOWED
    for use in (
        RightsUse.MODEL_PROCESSING,
        RightsUse.EXTERNAL_MODEL_TRANSFER,
        RightsUse.EXECUTION,
        RightsUse.EXCERPTING,
        RightsUse.REDISTRIBUTION,
    ):
        assert by_use[use].decision is RightsDecision.UNKNOWN
    assert "arXiv API terms of use" in by_use[RightsUse.METADATA_INDEXING].basis
    assert "2026-12-16" in by_use[RightsUse.METADATA_INDEXING].basis
    assert by_use[RightsUse.METADATA_INDEXING].checked_at == NOW
    assert by_use[RightsUse.METADATA_INDEXING].responsible_role == "curator"


def test_settings_resolution_prefers_explicit_then_fetcher_then_env(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SL_USER_AGENT", "env-agent/1")
    explicit = LiveSourceSettings(user_agent="explicit/1")
    fetcher_settings = LiveSourceSettings(user_agent="fetcher/1")
    fetcher = HttpxFetcher(fetcher_settings)

    assert resolve_settings(explicit, fetcher) is explicit
    assert resolve_settings(None, fetcher) is fetcher_settings
    assert resolve_settings(None, None).user_agent == "env-agent/1"

    class BareFetcher:
        def get(self, url: str) -> object:
            raise NotImplementedError

    assert resolve_settings(None, BareFetcher()).user_agent == "env-agent/1"  # type: ignore[arg-type]


@respx.mock
def test_retry_after_is_honoured_for_429() -> None:
    sleeps: list[float] = []
    respx.get(ARXIV_URL).mock(
        side_effect=[
            httpx.Response(429, headers={"Retry-After": "60"}),
            httpx.Response(200, content=b"ok"),
        ]
    )
    fetcher = HttpxFetcher(_settings(), sleep=sleeps.append)

    assert fetcher.get(ARXIV_URL).body == b"ok"
    assert sleeps == [60.0]


@respx.mock
def test_non_numeric_retry_after_falls_back_to_backoff() -> None:
    sleeps: list[float] = []
    respx.get(ARXIV_URL).mock(
        side_effect=[
            httpx.Response(429, headers={"Retry-After": "Wed, 16 Dec 2026 00:00:00 GMT"}),
            httpx.Response(200, content=b"ok"),
        ]
    )
    fetcher = HttpxFetcher(_settings(), sleep=sleeps.append)

    fetcher.get(ARXIV_URL)

    assert sleeps == [1.0]


def test_settings_repr_does_not_leak_the_openreview_token() -> None:
    settings = LiveSourceSettings(openreview_token="secret-token")

    assert "secret-token" not in repr(settings)
