from __future__ import annotations

import uuid
from datetime import datetime

import pytest
from pydantic import ValidationError

from app.domain.types import EvidenceSpan, Provenance


def _span(**overrides: object) -> EvidenceSpan:
    base: dict[str, object] = {
        "project_id": uuid.uuid4(),
        "actor": "librarian",
        "provenance": Provenance(source="fixture"),
        "version_id": uuid.uuid4(),
        "locator": "review-2#paragraph-3",
        "artifact_digest": "a" * 64,
        "text_digest": "b" * 64,
        "extractor": "pdf-v1",
    }
    base.update(overrides)
    return EvidenceSpan(**base)


def test_span_requires_resolvable_locator() -> None:
    with pytest.raises(ValidationError):
        _span(locator="")


def test_span_digests_must_be_sha256_hex() -> None:
    with pytest.raises(ValidationError):
        _span(artifact_digest="not-a-digest")


def test_naive_timestamps_are_rejected() -> None:
    with pytest.raises(ValidationError):
        _span(created_at=datetime(2026, 1, 1))


def test_records_are_immutable() -> None:
    span = _span()
    with pytest.raises(ValidationError):
        span.locator = "other"
