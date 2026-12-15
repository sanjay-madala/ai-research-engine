from __future__ import annotations

from app.discovery.screening import (
    Incompatibility,
    MethodProfile,
    RejectionLog,
    TaskProfile,
    screen,
)


def test_streaming_method_cannot_solve_online_task() -> None:
    method = MethodProfile(name="streaming-summary", streaming=True)
    task = TaskProfile(name="online-forecast", online=True)
    result = screen(method, task)
    assert not result.compatible
    assert result.rejections[0].code == "streaming_cannot_solve_online"
    assert "future observations" in result.rejections[0].detail


def test_streaming_method_is_fine_offline() -> None:
    result = screen(MethodProfile(name="streaming-summary", streaming=True), TaskProfile(name="batch"))
    assert result.compatible
    assert result.rejections == ()


def test_specialized_hardware_speedup_cannot_meet_cpu_budget() -> None:
    method = MethodProfile(
        name="tpu-kernel", measured_hardware=("tpu",), specialized_hardware=("tpu",)
    )
    result = screen(method, TaskProfile(name="cpu-pilot", cpu_only=True))
    assert not result.compatible
    assert result.rejections[0].code == "specialized_hardware_cannot_meet_cpu_budget"


def test_cpu_measurement_satisfies_cpu_budget() -> None:
    method = MethodProfile(name="cpu-kernel", measured_hardware=("cpu",), specialized_hardware=("tpu",))
    assert screen(method, TaskProfile(name="cpu-pilot", cpu_only=True)).compatible


def test_new_evidence_overrides_a_hard_rejection() -> None:
    method = MethodProfile(name="streaming-summary", streaming=True)
    task = TaskProfile(name="online-forecast", online=True)
    assert screen(method, task, new_evidence=True).compatible


def test_rejection_log_prevents_repeating_the_same_suggestion() -> None:
    log = RejectionLog()
    method = MethodProfile(name="streaming-summary", streaming=True)
    task = TaskProfile(name="online-forecast", online=True)
    rejection: Incompatibility = screen(method, task).rejections[0]
    assert log.record(rejection)
    assert not log.record(rejection)
    assert log.is_rejected(rejection.suggestion_key)
    assert log.entries() == (rejection,)


def test_distinct_suggestions_are_both_recorded() -> None:
    log = RejectionLog()
    first = screen(
        MethodProfile(name="streaming-summary", streaming=True),
        TaskProfile(name="online-forecast", online=True),
    ).rejections[0]
    second = screen(
        MethodProfile(name="tpu-kernel", measured_hardware=("tpu",), specialized_hardware=("tpu",)),
        TaskProfile(name="cpu-pilot", cpu_only=True),
    ).rejections[0]
    assert log.record(first)
    assert log.record(second)
    assert len(log.entries()) == 2
