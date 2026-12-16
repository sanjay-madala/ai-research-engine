from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx

from app.domain.types import DecisionCategory, RightsDecision, RightsUse
from app.ingest.http import LiveSourceSettings, PermissionDenied
from app.ingest.http_client import HttpxFetcher
from app.ingest.openreview import OpenReviewAdapter
from app.ingest.retry import PermissionDeniedError as SourcePermissionDenied
from app.ingest.retry import VersionUnavailableError
from app.ingest.rights_matrix import RightsMatrix

FIXTURE_ROOT = Path(__file__).resolve().parents[1] / "fixtures" / "corpus" / "openreview"
API = "https://api2.openreview.net/notes"
CHECKED = datetime(2026, 12, 16, tzinfo=UTC)


def _notes(name: str) -> list[dict[str, Any]]:
    data: dict[str, Any] = json.loads((FIXTURE_ROOT / name).read_text())
    return list(data["notes"])


def _note(name: str, note_id: str) -> dict[str, Any]:
    return next(note for note in _notes(name) if note["id"] == note_id)


def _adapter(*, token: str | None = "tok-123", invitation: str | None = None) -> OpenReviewAdapter:
    settings = LiveSourceSettings(openreview_token=token)
    fetcher = HttpxFetcher(settings, sleep=lambda _: None)
    return OpenReviewAdapter(
        None, fetcher=fetcher, settings=settings, invitation=invitation
    )


@respx.mock
def test_live_notes_by_forum_requests_the_forum() -> None:
    route = respx.get(API).mock(
        return_value=httpx.Response(200, json={"notes": _notes("v2_notes.json")})
    )
    adapter = _adapter()

    raws = adapter.notes_by_forum("S2")

    assert route.calls[0].request.url.params["forum"] == "S2"
    assert {json.loads(raw.payload)["id"] for raw in raws} == {"S2", "R2", "A2", "D2"}


@respx.mock
async def test_live_nested_replies_are_followed_recursively() -> None:
    respx.get(API).mock(return_value=httpx.Response(200, json={"notes": _notes("v2_notes.json")}))
    adapter = _adapter()

    replies = await adapter.list_replies("S2")

    assert [json.loads(reply.payload)["id"] for reply in replies] == ["R2", "A2", "D2"]


@respx.mock
async def test_live_decision_string_is_preserved_and_venue_verified() -> None:
    respx.get(API).mock(return_value=httpx.Response(200, json={"notes": [_note("v2_notes.json", "D2")]}))
    adapter = _adapter()

    record = await adapter.normalize(await adapter.fetch_metadata("D2"))

    assert record.decision == "Reject (Poster)"
    assert record.normalized_decision is DecisionCategory.PEER_REVIEWED_REJECTION
    assert record.label_source.value == "venue_verified"
    assert record.fields["api_generation"] == 2


@respx.mock
async def test_live_v2_wrapped_values_normalize_like_v1() -> None:
    respx.get(API).mock(return_value=httpx.Response(200, json={"notes": [_note("v2_notes.json", "S2")]}))
    adapter = _adapter()

    record = await adapter.normalize(await adapter.fetch_metadata("S2"))

    assert record.title == "Calibrated abstention for retrieval agents"
    assert record.authors == ("B. Li", "K. Muller")
    assert record.published_time == datetime.fromtimestamp(1700000100000 / 1000, tz=UTC)
    assert record.forum == "S2"


@respx.mock
async def test_live_v1_plain_fields_still_normalize() -> None:
    respx.get(API).mock(return_value=httpx.Response(200, json={"notes": [_note("v1_notes.json", "F1")]}))
    adapter = _adapter()

    record = await adapter.normalize(await adapter.fetch_metadata("F1"))

    assert record.fields["api_generation"] == 1
    assert record.invitation == "ICLR.cc/2018/Conference/-/Blind_Submission"
    assert record.created_time == datetime.fromtimestamp(1510000000000 / 1000, tz=UTC)


@respx.mock
def test_live_notes_by_invitation_requests_the_invitation() -> None:
    invitation = "ICLR.cc/2024/Conference/Submission10/-/Official_Review"
    route = respx.get(API).mock(
        return_value=httpx.Response(200, json={"notes": [_note("v2_notes.json", "R2")]})
    )
    adapter = _adapter()

    raws = adapter.notes_by_invitation(invitation)

    params = route.calls[0].request.url.params
    assert params["invitation"] == invitation
    assert params["offset"] == "0"
    assert [json.loads(raw.payload)["id"] for raw in raws] == ["R2"]


@respx.mock
async def test_live_discover_uses_the_configured_invitation() -> None:
    invitation = "ICLR.cc/2024/Conference/Submission10/-/Decision"
    route = respx.get(API).mock(
        return_value=httpx.Response(200, json={"notes": [_note("v2_notes.json", "D2")]})
    )
    adapter = _adapter(invitation=invitation)

    page = await adapter.discover()

    assert route.calls[0].request.url.params["invitation"] == invitation
    assert page.external_ids == ("D2",)
    assert page.next_cursor is None


@respx.mock
async def test_live_429_is_retried_then_succeeds() -> None:
    route = respx.get(API).mock(
        side_effect=[
            httpx.Response(429),
            httpx.Response(200, json={"notes": [_note("v2_notes.json", "S2")]}),
        ]
    )
    adapter = _adapter()

    raw = await adapter.fetch_metadata("S2")

    assert route.call_count == 2
    assert json.loads(raw.payload)["id"] == "S2"


@respx.mock
async def test_live_403_stops_after_one_attempt() -> None:
    route = respx.get(API).mock(return_value=httpx.Response(403))
    adapter = _adapter()

    with pytest.raises(PermissionDenied):
        await adapter.fetch_metadata("S2")

    assert route.call_count == 1


def test_without_token_reports_the_bot_challenge_without_any_request() -> None:
    with respx.mock:  # any request would fail: no route is mocked
        adapter = _adapter(token=None)

        with pytest.raises(PermissionDenied) as excinfo:
            adapter.notes_by_forum("S2")

    message = str(excinfo.value)
    assert "bot challenge" in message
    assert "OPENREVIEW_TOKEN" in message
    assert isinstance(excinfo.value, SourcePermissionDenied)


@respx.mock
def test_token_is_sent_as_a_bearer_header() -> None:
    route = respx.get(API).mock(return_value=httpx.Response(200, json={"notes": []}))

    _adapter(token="secret-token").notes_by_forum("S2")

    assert route.calls[0].request.headers["Authorization"] == "Bearer secret-token"


@respx.mock
def test_live_fetch_records_per_artefact_rights() -> None:
    respx.get(API).mock(return_value=httpx.Response(200, json={"notes": [_note("v2_notes.json", "S2")]}))
    matrix = RightsMatrix()
    settings = LiveSourceSettings(openreview_token="tok-123")
    adapter = OpenReviewAdapter(
        None,
        fetcher=HttpxFetcher(settings, sleep=lambda _: None),
        settings=settings,
        rights=matrix,
        rights_checked_at=CHECKED,
    )

    adapter.notes_by_forum("S2")

    records = matrix.records("S2")
    decisions = {record.use: record.decision for record in records}
    assert decisions[RightsUse.METADATA_INDEXING] is RightsDecision.ALLOWED
    assert decisions[RightsUse.EXCERPTING] is RightsDecision.UNKNOWN
    assert "OpenReview API terms of use" in records[0].basis
    assert "2026-12-16" in records[0].basis


@respx.mock
async def test_live_exact_version_resolution() -> None:
    respx.get(API).mock(return_value=httpx.Response(200, json={"notes": [_note("v2_notes.json", "S2")]}))
    adapter = _adapter()

    raw = await adapter.fetch_version("S2", "1")

    assert raw.revision == "1"

    with pytest.raises(VersionUnavailableError):
        await adapter.fetch_version("S2", "99")


@respx.mock
def test_exported_token_reaches_the_request_header(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENREVIEW_TOKEN", "env-token")
    monkeypatch.setenv("OPENREVIEW_BASE_URL", "https://openreview.example.test")
    route = respx.get("https://openreview.example.test/notes").mock(
        return_value=httpx.Response(200, json={"notes": []})
    )
    adapter = OpenReviewAdapter(None, fetcher=HttpxFetcher())

    adapter.notes_by_forum("S2")

    assert route.calls[0].request.headers["Authorization"] == "Bearer env-token"


@respx.mock
def test_adapter_reuses_the_fetchers_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OPENREVIEW_TOKEN", raising=False)
    settings = LiveSourceSettings(openreview_token="tok-123")
    route = respx.get(API).mock(return_value=httpx.Response(200, json={"notes": []}))
    adapter = OpenReviewAdapter(None, fetcher=HttpxFetcher(settings))

    adapter.notes_by_forum("S2")

    assert route.calls[0].request.headers["Authorization"] == "Bearer tok-123"
