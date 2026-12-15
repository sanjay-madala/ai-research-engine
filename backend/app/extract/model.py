"""Model task boundary (spec section 9, ruling R6).

No real LLM calls in this slice: tasks run behind a ``ModelCaller`` protocol
and tests use ``DeterministicFixtureModel``, which answers only requests that
were registered up front and raises for anything else instead of fabricating.
"""

from __future__ import annotations

import copy
import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Protocol

MODEL_TASK_SCHEMA_VERSION = "model-task/1.0"


class ModelTask(StrEnum):
    LIBRARIAN = "librarian"
    HISTORIAN = "historian"
    REVIEWER = "reviewer"
    MECHANISM_ANALYST = "mechanism_analyst"
    TAXONOMY = "taxonomy"


@dataclass(frozen=True)
class ModelRequest:
    task: ModelTask
    payload: Mapping[str, Any]
    schema_version: str = MODEL_TASK_SCHEMA_VERSION

    def digest(self) -> str:
        canonical = json.dumps(
            {"task": self.task.value, "payload": self.payload},
            sort_keys=True,
            default=str,
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class ModelResponse:
    request_digest: str
    output: Mapping[str, Any]
    model: str = "fixture"


class ModelCaller(Protocol):
    async def complete(self, request: ModelRequest) -> ModelResponse: ...


class MissingFixtureResponse(LookupError):
    """The deterministic model has no registered answer for this request."""


@dataclass(frozen=True)
class FixtureResponse:
    task: ModelTask
    payload: Mapping[str, Any]
    output: Mapping[str, Any]


@dataclass
class DeterministicFixtureModel:
    responses: Sequence[FixtureResponse] = ()
    model: str = "fixture-deterministic"
    calls: list[ModelRequest] = field(default_factory=list)

    def __post_init__(self) -> None:
        self._by_digest: dict[str, Mapping[str, Any]] = {}
        for fixture in self.responses:
            digest = ModelRequest(task=fixture.task, payload=fixture.payload).digest()
            self._by_digest[digest] = copy.deepcopy(dict(fixture.output))

    async def complete(self, request: ModelRequest) -> ModelResponse:
        self.calls.append(request)
        digest = request.digest()
        if digest not in self._by_digest:
            raise MissingFixtureResponse(
                f"no fixture response for {request.task.value} request {digest}"
            )
        return ModelResponse(
            request_digest=digest,
            output=copy.deepcopy(self._by_digest[digest]),
            model=self.model,
        )
