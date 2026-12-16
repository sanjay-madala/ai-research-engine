from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from app.domain.types import DecisionCategory, DecisionLabelSource
from app.ingest.adapter import ReplyLister
from app.ingest.coverage import IntakeRecord, primary_rejection_cohort
from app.ingest.openreview import OpenReviewAdapter
from app.ingest.retry import VersionUnavailableError

FIXTURE_ROOT = Path(__file__).resolve().parents[1] / "fixtures" / "corpus" / "openreview"


def _adapter() -> OpenReviewAdapter:
    return OpenReviewAdapter(FIXTURE_ROOT)


def _notes(name: str) -> list[dict[str, object]]:
    return json.loads((FIXTURE_ROOT / name).read_text())["notes"]


def test_api_generation_is_detected_per_note() -> None:
    v1_note = _notes("v1_notes.json")[0]
    v2_note = _notes("v2_notes.json")[0]

    assert OpenReviewAdapter.detect_api_generation(v1_note) == 1
    assert OpenReviewAdapter.detect_api_generation(v2_note) == 2


def test_venues_are_discovered_from_both_generations() -> None:
    adapter = _adapter()

    assert adapter.venues() == ["ICLR.cc/2018/Conference", "ICLR.cc/2024/Conference"]


async def test_v1_and_v2_normalize_to_one_shape() -> None:
    adapter = _adapter()

    v1 = await adapter.normalize(await adapter.fetch_metadata("F1"))
    v2 = await adapter.normalize(await adapter.fetch_metadata("S2"))

    assert v1.source == v2.source == "openreview"
    assert v1.forum == "F1"
    assert v2.forum == "S2"
    assert v1.invitation == "ICLR.cc/2018/Conference/-/Blind_Submission"
    assert v2.invitation == "ICLR.cc/2024/Conference/-/Submission"
    assert v1.title == "Deep kernels for spatio-temporal data"
    assert v2.title == "Calibrated abstention for retrieval agents"
    assert v2.authors == ("B. Li", "K. Muller")
    assert v1.created_time == datetime.fromtimestamp(1510000000000 / 1000, tz=UTC)
    assert v2.published_time == datetime.fromtimestamp(1700000100000 / 1000, tz=UTC)
    assert v1.fields["api_generation"] == 1
    assert v2.fields["api_generation"] == 2


async def test_decision_string_is_preserved_verbatim() -> None:
    adapter = _adapter()

    record = await adapter.normalize(await adapter.fetch_metadata("D2"))

    assert record.decision == "Reject (Poster)"
    assert record.normalized_decision is DecisionCategory.PEER_REVIEWED_REJECTION


async def test_nested_replies_are_followed_recursively() -> None:
    adapter = _adapter()

    assert isinstance(adapter, ReplyLister)
    replies = await adapter.list_replies("F1")
    ids = [json.loads(reply.payload)["id"] for reply in replies]

    assert ids == ["R1", "A1", "M1"]
    assert "A1" in ids  # reply to a reply, not directly to the forum


async def test_nested_replies_v2() -> None:
    adapter = _adapter()

    replies = await adapter.list_replies("S2")
    ids = [json.loads(reply.payload)["id"] for reply in replies]

    assert ids == ["R2", "A2", "D2"]


async def test_version_resolution_is_exact() -> None:
    adapter = _adapter()
    versions = adapter.available_versions("F1")

    assert len(versions) == 2
    raw = await adapter.fetch_version("F1", versions[0])
    assert json.loads(raw.payload)["tmdate"] == 1510100000000

    with pytest.raises(VersionUnavailableError):
        await adapter.fetch_version("F1", "does-not-exist")


async def test_venue_year_is_derived_from_venue_id() -> None:
    adapter = _adapter()

    v1 = await adapter.normalize(await adapter.fetch_metadata("F1"))
    v2 = await adapter.normalize(await adapter.fetch_metadata("S2"))

    assert v1.year == 2018
    assert v2.year == 2024


async def test_official_decision_notes_are_venue_verified() -> None:
    adapter = _adapter()

    meta = await adapter.normalize(await adapter.fetch_metadata("M1"))
    decision = await adapter.normalize(await adapter.fetch_metadata("D2"))
    review = await adapter.normalize(await adapter.fetch_metadata("R1"))

    assert meta.label_source is DecisionLabelSource.VENUE_VERIFIED
    assert decision.label_source is DecisionLabelSource.VENUE_VERIFIED
    assert review.label_source is DecisionLabelSource.DATASET_REPORTED


async def test_primary_rejection_cohort_is_reachable_from_venue_notes() -> None:
    adapter = _adapter()
    records = [
        await adapter.normalize(await adapter.fetch_metadata(note_id))
        for note_id in ("M1", "D2", "R1")
    ]
    intake = [
        IntakeRecord(
            record_id=record.external_id,
            year=record.year,
            domain="ml",
            decision=record.normalized_decision,
            label_source=record.label_source,
            venue_verified=record.label_source is DecisionLabelSource.VENUE_VERIFIED,
        )
        for record in records
    ]

    cohort = primary_rejection_cohort(intake)

    assert {record.record_id for record in cohort} == {"M1", "D2"}


async def test_meta_review_text_becomes_the_decision_note() -> None:
    adapter = _adapter()

    meta = await adapter.normalize(await adapter.fetch_metadata("M1"))

    assert meta.decision_note is not None
    assert "central comparison" in meta.decision_note


async def test_discover_lists_forums_and_checkpoint_records_times() -> None:
    adapter = _adapter()

    page = await adapter.discover()

    assert page.external_ids == ("F1", "S2")
    checkpoint = adapter.checkpoint()
    assert checkpoint.upstream_revision
    assert checkpoint.retrieved_at is not None
