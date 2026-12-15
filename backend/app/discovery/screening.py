"""Hard-incompatibility screen before synthesis (spec section 7.2).

Two structural mismatches are screened without a model: a method that needs
future observations cannot solve an online task, and a speedup measured only
on specialized hardware cannot satisfy a CPU-only budget without new
evidence. Recorded rejections suppress the same suggestion later.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class MethodProfile(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str = Field(min_length=1)
    streaming: bool = False
    requires_future_observations: bool = False
    measured_hardware: tuple[str, ...] = ()
    specialized_hardware: tuple[str, ...] = ()


class TaskProfile(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str = Field(min_length=1)
    online: bool = False
    cpu_only: bool = False
    hardware_budget: tuple[str, ...] = ()


class Incompatibility(BaseModel):
    model_config = ConfigDict(frozen=True)

    code: str
    method: str
    task: str
    detail: str
    suggestion_key: str


class ScreenResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    compatible: bool
    rejections: tuple[Incompatibility, ...] = ()


def screen(method: MethodProfile, task: TaskProfile, new_evidence: bool = False) -> ScreenResult:
    rejections: list[Incompatibility] = []
    if (
        (method.streaming or method.requires_future_observations)
        and task.online
        and not new_evidence
    ):
        rejections.append(
            Incompatibility(
                code="streaming_cannot_solve_online",
                method=method.name,
                task=task.name,
                detail=(
                    "a streaming method needing future observations cannot directly solve "
                    "an online task"
                ),
                suggestion_key=f"streaming_cannot_solve_online:{method.name}:{task.name}",
            )
        )
    if (
        method.specialized_hardware
        and task.cpu_only
        and "cpu" not in method.measured_hardware
        and not new_evidence
    ):
        rejections.append(
            Incompatibility(
                code="specialized_hardware_cannot_meet_cpu_budget",
                method=method.name,
                task=task.name,
                detail=(
                    "the speedup was measured only on "
                    f"{', '.join(method.specialized_hardware)}; a CPU-only budget needs "
                    "new evidence"
                ),
                suggestion_key=(
                    f"specialized_hardware_cannot_meet_cpu_budget:{method.name}:{task.name}"
                ),
            )
        )
    return ScreenResult(compatible=not rejections, rejections=tuple(rejections))


class RejectionLog:
    """Remembers rejected suggestions so the same one is not generated again."""

    def __init__(self) -> None:
        self._entries: dict[str, Incompatibility] = {}

    def record(self, rejection: Incompatibility) -> bool:
        if rejection.suggestion_key in self._entries:
            return False
        self._entries[rejection.suggestion_key] = rejection
        return True

    def is_rejected(self, suggestion_key: str) -> bool:
        return suggestion_key in self._entries

    def entries(self) -> tuple[Incompatibility, ...]:
        return tuple(self._entries.values())
