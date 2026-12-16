from __future__ import annotations

import importlib.util
import math

import pytest

from app.workspace.base import RegisteredTokenizer
from app.workspace.tokens import (
    CharRatioCounter,
    TiktokenCounter,
    TokenizerUnavailable,
    counter_for,
    counter_registration,
    make_counter,
    registered_tokenizers,
)

TIKTOKEN_INSTALLED = importlib.util.find_spec("tiktoken") is not None


def test_char_ratio_counter_is_registered_as_a_heuristic() -> None:
    registration = CharRatioCounter().registration

    assert registration.kind == "heuristic"
    assert "estimate" in registration.note.lower()
    assert "not the model's tokenizer" in registration.note.lower()


def test_char_ratio_counter_counts_ceil_of_length_over_ratio() -> None:
    counter = CharRatioCounter(chars_per_token=4.0)

    assert counter.count("") == 0
    assert counter.count("abcd") == 1
    assert counter.count("abcde") == 2
    assert counter.count("x" * 9) == math.ceil(9 / 4)


def test_char_ratio_counter_rejects_non_positive_ratio() -> None:
    with pytest.raises(ValueError):
        CharRatioCounter(chars_per_token=0)


def test_registry_lists_the_heuristic_under_its_registration_name() -> None:
    names = [registration.name for registration in registered_tokenizers()]

    assert CharRatioCounter().registration.name in names
    assert all(
        registration.kind in {"exact", "heuristic"} for registration in registered_tokenizers()
    )


def test_registry_never_presents_the_heuristic_as_exact() -> None:
    kinds = {
        registration.name: registration.kind for registration in registered_tokenizers()
    }

    assert kinds[CharRatioCounter().registration.name] == "heuristic"


def test_make_counter_rejects_unknown_tokenizer() -> None:
    with pytest.raises(TokenizerUnavailable):
        make_counter("tokenizer-that-does-not-exist")


def test_counter_for_a_heuristic_registration_returns_the_heuristic() -> None:
    registration = RegisteredTokenizer(name="char-ratio", kind="heuristic")

    counter = counter_for(registration)

    assert isinstance(counter, CharRatioCounter)


def test_counter_for_an_exact_registration_never_downgrades_to_heuristic() -> None:
    registration = RegisteredTokenizer(name="char-ratio", kind="exact")

    with pytest.raises(TokenizerUnavailable):
        counter_for(registration)


def test_counter_registration_requires_a_declared_kind() -> None:
    class Anonymous:
        def count(self, text: str) -> int:
            return len(text)

    with pytest.raises(TokenizerUnavailable):
        counter_registration(Anonymous())


@pytest.mark.skipif(TIKTOKEN_INSTALLED, reason="tiktoken is installed")
def test_tiktoken_counter_refuses_to_pose_as_exact_when_missing() -> None:
    with pytest.raises(TokenizerUnavailable):
        TiktokenCounter()


@pytest.mark.skipif(TIKTOKEN_INSTALLED, reason="tiktoken is installed")
def test_registry_claims_no_exact_tokenizer_without_tiktoken() -> None:
    assert all(
        registration.kind == "heuristic" for registration in registered_tokenizers()
    )


@pytest.mark.skipif(not TIKTOKEN_INSTALLED, reason="tiktoken is not installed")
def test_registry_lists_tiktoken_as_exact_when_installed() -> None:
    assert any(registration.kind == "exact" for registration in registered_tokenizers())


@pytest.mark.skipif(not TIKTOKEN_INSTALLED, reason="tiktoken is not installed")
def test_tiktoken_counter_registers_the_exact_encoding_name() -> None:
    counter = TiktokenCounter(encoding_name="cl100k_base")

    registration = counter.registration

    assert registration.kind == "exact"
    assert "cl100k_base" in registration.name
    assert counter.count("hello world") > 0
