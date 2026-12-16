"""Registered token counting (spec section 8, ruling R19).

A counter is registered together with its kind. ``exact`` is only claimed when
the model's real tokenizer is available; otherwise the counter is a
``heuristic`` estimate and says so in its registration note. A heuristic is
never presented as the model's tokenizer.
"""

from __future__ import annotations

import importlib.util
import math
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from app.workspace.base import RegisteredTokenizer, TokenCounter


class TokenizerUnavailable(RuntimeError):
    """The requested tokenizer is not installed or not registered."""


@dataclass(frozen=True)
class CharRatioCounter:
    """Heuristic estimate: characters divided by a fixed ratio."""

    chars_per_token: float = 4.0

    def __post_init__(self) -> None:
        if self.chars_per_token <= 0:
            raise ValueError("chars_per_token must be positive")

    @property
    def registration(self) -> RegisteredTokenizer:
        return RegisteredTokenizer(
            name="char-ratio",
            kind="heuristic",
            note=(
                f"Estimate only: characters / {self.chars_per_token:g}. "
                "This is not the model's tokenizer."
            ),
        )

    def count(self, text: str) -> int:
        if not text:
            return 0
        return math.ceil(len(text) / self.chars_per_token)


@dataclass(frozen=True)
class TiktokenCounter:
    """Exact count for a named tiktoken encoding, when tiktoken is importable."""

    encoding_name: str = "cl100k_base"
    _encoding: Any = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        try:
            import tiktoken  # type: ignore[import-not-found]
        except ImportError as exc:
            raise TokenizerUnavailable(
                "tiktoken is not installed; no exact tokenizer is available"
            ) from exc
        try:
            encoding = tiktoken.get_encoding(self.encoding_name)
        except ValueError as exc:
            raise TokenizerUnavailable(
                f"tiktoken has no encoding named {self.encoding_name!r}"
            ) from exc
        object.__setattr__(self, "_encoding", encoding)

    @classmethod
    def available(cls) -> bool:
        return importlib.util.find_spec("tiktoken") is not None

    @property
    def registration(self) -> RegisteredTokenizer:
        return RegisteredTokenizer(
            name=f"tiktoken:{self.encoding_name}",
            kind="exact",
            note=(
                f"Exact for the {self.encoding_name} encoding; "
                "the model registration names its own tokenizer."
            ),
        )

    def count(self, text: str) -> int:
        return len(self._encoding.encode(text))


TokenizerFactory = Callable[[], TokenCounter]


def _factories() -> dict[str, TokenizerFactory]:
    factories: dict[str, TokenizerFactory] = {"char-ratio": CharRatioCounter}
    if TiktokenCounter.available():
        default = TiktokenCounter()
        factories[default.registration.name] = TiktokenCounter
    return factories


def registered_tokenizers() -> tuple[RegisteredTokenizer, ...]:
    """Every tokenizer available here, each with its declared kind."""
    return tuple(counter_registration(factory()) for factory in _factories().values())


def counter_registration(counter: TokenCounter) -> RegisteredTokenizer:
    registration = getattr(counter, "registration", None)
    if not isinstance(registration, RegisteredTokenizer):
        raise TokenizerUnavailable("counter does not declare a tokenizer registration")
    return registration


def make_counter(name: str) -> TokenCounter:
    factory = _factories().get(name)
    if factory is None:
        known = ", ".join(sorted(_factories())) or "none"
        raise TokenizerUnavailable(f"no tokenizer registered as {name!r}; known: {known}")
    return factory()


def counter_for(registration: RegisteredTokenizer) -> TokenCounter:
    """Resolve a model registration's tokenizer without ever downgrading its kind."""
    counter = make_counter(registration.name)
    actual = counter_registration(counter)
    if registration.kind == "exact" and actual.kind != "exact":
        raise TokenizerUnavailable(
            f"{registration.name!r} is registered as exact but only a "
            f"{actual.kind} counter is available"
        )
    return counter
