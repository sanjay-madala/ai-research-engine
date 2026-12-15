from __future__ import annotations

import pytest

from app.ingest.retry import (
    PermissionDeniedError,
    RetryPolicy,
    TransientSourceError,
    retry_async,
)


class Recorder:
    def __init__(self) -> None:
        self.delays: list[float] = []

    async def sleep(self, delay: float) -> None:
        self.delays.append(delay)


async def test_transient_failure_is_retried_with_backoff() -> None:
    recorder = Recorder()
    calls = 0

    async def flaky() -> str:
        nonlocal calls
        calls += 1
        if calls < 3:
            raise TransientSourceError("upstream timeout")
        return "ok"

    result = await retry_async(flaky, policy=RetryPolicy(), sleep=recorder.sleep)

    assert result == "ok"
    assert calls == 3
    assert recorder.delays == [0.5, 1.0]


async def test_retries_stop_after_three_retries() -> None:
    recorder = Recorder()
    calls = 0

    async def always_failing() -> str:
        nonlocal calls
        calls += 1
        raise TransientSourceError("upstream timeout")

    with pytest.raises(TransientSourceError):
        await retry_async(always_failing, policy=RetryPolicy(), sleep=recorder.sleep)

    assert calls == 4
    assert recorder.delays == [0.5, 1.0, 2.0]


async def test_permission_denial_stops_immediately() -> None:
    recorder = Recorder()
    calls = 0

    async def denied() -> str:
        nonlocal calls
        calls += 1
        raise PermissionDeniedError("403 from upstream")

    with pytest.raises(PermissionDeniedError):
        await retry_async(denied, policy=RetryPolicy(), sleep=recorder.sleep)

    assert calls == 1
    assert recorder.delays == []


async def test_unrelated_exception_is_not_retried() -> None:
    recorder = Recorder()
    calls = 0

    async def broken() -> str:
        nonlocal calls
        calls += 1
        raise ValueError("bug in adapter")

    with pytest.raises(ValueError):
        await retry_async(broken, policy=RetryPolicy(), sleep=recorder.sleep)

    assert calls == 1
    assert recorder.delays == []


async def test_policy_is_configurable() -> None:
    recorder = Recorder()

    async def failing() -> str:
        raise TransientSourceError("rate limited")

    with pytest.raises(TransientSourceError):
        await retry_async(
            failing,
            policy=RetryPolicy(max_retries=1, base_delay_seconds=2.0),
            sleep=recorder.sleep,
        )

    assert recorder.delays == [2.0]
