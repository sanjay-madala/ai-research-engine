"""Research workspace contracts: token accounting, context packing, model gateway.

Owned by the orchestrator. Implementations live in app/workspace/.

Spec section 8: a provider's advertised context, usable input, maximum output
and actual tokenizer are registered separately, and packing is verified against
the final serialized request, not an estimate.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Literal, Protocol


class UnknownReference(Exception):
    """A model output referenced an ID that is not in the actual input."""


class TokenCounter(Protocol):
    def count(self, text: str) -> int: ...


@dataclass(frozen=True)
class RegisteredTokenizer:
    name: str
    kind: Literal["exact", "heuristic"]
    note: str = ""


@dataclass(frozen=True)
class EvidenceItem:
    id: str
    kind: str
    text: str
    mandatory: bool = False
    group_id: str | None = None
    mechanism: str | None = None
    relevance: float = 0.0


@dataclass(frozen=True)
class PackingLimits:
    max_input_tokens: int
    max_output_tokens: int
    max_cost_usd: float


@dataclass(frozen=True)
class PackingManifest:
    included_ids: tuple[str, ...]
    omitted_ids: tuple[str, ...]
    order: tuple[str, ...]
    token_count: int
    model: str
    prompt_version: str
    partitioned: bool


@dataclass(frozen=True)
class PackedRequest:
    text: str
    manifest: PackingManifest


class Packer(Protocol):
    def pack(
        self,
        items: Sequence[EvidenceItem],
        limits: PackingLimits,
        counter: TokenCounter,
        model: str,
        prompt_version: str,
    ) -> tuple[PackedRequest, ...]: ...


@dataclass(frozen=True)
class ModelRegistration:
    provider: str
    model_id: str
    revision: str
    advertised_context: int
    usable_input: int
    max_output: int
    tokenizer: RegisteredTokenizer
    release_date: date | None
    training_cutoff: date | None
    price_version: str
    approved: bool = False


@dataclass(frozen=True)
class Usage:
    input_tokens: int
    output_tokens: int
    cost_usd: float


@dataclass(frozen=True)
class TaskRequest:
    task: str
    model_policy: str
    prompt: str
    response_schema: dict[str, object] | None = None
    max_output_tokens: int = 1024
    temperature: float = 0.0


@dataclass(frozen=True)
class TaskResponse:
    text: str
    structured: dict[str, object] | None
    usage: Usage
    model_revision: str


class ModelGateway(Protocol):
    def complete(self, request: TaskRequest) -> TaskResponse: ...


def verify_references(referenced: Iterable[str], allowed: Iterable[str]) -> None:
    """Reject fabricated references: every ID must resolve against the input."""
    allowed_set = set(allowed)
    unknown = sorted({ref for ref in referenced if ref not in allowed_set})
    if unknown:
        raise UnknownReference(f"unknown references: {', '.join(unknown)}")


def collect_references(output: Mapping[str, Iterable[str]] | Iterable[str]) -> list[str]:
    if isinstance(output, Mapping):
        refs: list[str] = []
        for value in output.values():
            refs.extend(value)
        return refs
    return list(output)
