"""IN-02 OpenReview adapter (spec section 4.1).

Resolves venue IDs, detects the API generation per venue, normalizes v1 plain
fields and v2 wrapped values to one shape, captures forum/note/parent/
invitation/revision/publication times, follows nested public replies and keeps
the original venue decision string. Recorded notes are the default; with a
live fetcher the adapter queries the v2 notes API by forum and by invitation.
Anonymous API calls are answered with a bot challenge, so live use requires
``OPENREVIEW_TOKEN`` and is reported as permission denied when it is missing.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.ingest.adapter import (
    BaseAdapter,
    Checkpoint,
    CheckpointStore,
    DiscoveryPage,
    NormalizedRecord,
    RawRecord,
)
from app.ingest.coverage import normalize_decision
from app.ingest.http import HttpFetcher, LiveSourceSettings, PermissionDenied
from app.ingest.http_client import LiveRightsRecorder, PermissionDeniedError, resolve_settings
from app.ingest.retry import VersionUnavailableError
from app.ingest.rights_matrix import RightsMatrix

PAGE_SIZE = 10
VENUE_YEAR = re.compile(r"(?:^|/)((?:19|20)\d{2})(?:/|$)")
OFFICIAL_DECISION_INVITATION = re.compile(r"/(?:Decision|Meta_Review)$", re.IGNORECASE)
VENUE_PREFIX = re.compile(r"^(?P<venue>[^/]+\.cc/\d{4}/[^/]+)/")


def venue_year(venue_id: str | None) -> int | None:
    if not venue_id:
        return None
    match = VENUE_YEAR.search(venue_id)
    return int(match.group(1)) if match else None


def venue_from_invitation(invitation: str | None) -> str | None:
    if not invitation:
        return None
    match = VENUE_PREFIX.match(invitation)
    return match.group("venue") if match else None


def _as_utc(milliseconds: float | None) -> datetime | None:
    if milliseconds is None:
        return None
    return datetime.fromtimestamp(milliseconds / 1000, tz=UTC)


class OpenReviewAdapter(LiveRightsRecorder, BaseAdapter):
    source_id = "IN-02"
    source_name = "openreview"
    adapter_version = "1.0.0"

    def __init__(
        self,
        root: Path | None = None,
        *,
        fetcher: HttpFetcher | None = None,
        settings: LiveSourceSettings | None = None,
        invitation: str | None = None,
        rights_checked_at: datetime | None = None,
        checkpoints: CheckpointStore | None = None,
        rights: RightsMatrix | None = None,
    ) -> None:
        super().__init__(checkpoints=checkpoints, rights=rights)
        if root is None and fetcher is None:
            raise ValueError("OpenReviewAdapter needs a payload root or a live fetcher")
        self._root = root
        self._fetcher = fetcher
        self._settings = resolve_settings(settings, fetcher)
        self._invitation_id = invitation
        self._rights_checked_at = rights_checked_at
        self._live_notes: list[dict[str, Any]] = []

    @property
    def is_live(self) -> bool:
        return self._fetcher is not None

    def _fixture_root(self) -> Path:
        if self._root is None:
            raise ValueError("recorded payloads are not available in live mode")
        return self._root

    def _load(self) -> list[dict[str, Any]]:
        if self._fetcher is not None:
            return list(self._live_notes)
        notes: list[dict[str, Any]] = []
        for path in sorted(self._fixture_root().glob("*_notes.json")):
            data = json.loads(path.read_bytes())
            for note in data["notes"]:
                notes.append({**note, "_venue_id": data["venue_id"]})
        return notes

    def _fingerprint(self) -> str:
        digest = hashlib.sha256()
        for path in sorted(self._fixture_root().glob("*_notes.json")):
            digest.update(path.read_bytes())
        return digest.hexdigest()

    def _get_notes(self, params: dict[str, str]) -> list[dict[str, Any]]:
        fetcher = self._fetcher
        if fetcher is None:
            raise ValueError("no live fetcher configured")
        if not self._settings.openreview_token:
            raise PermissionDeniedError(
                "OpenReview answers anonymous API calls with a bot challenge (403); "
                "set OPENREVIEW_TOKEN to fetch live"
            )
        try:
            response = fetcher.get(f"{self._settings.openreview_base_url}/notes", params=params)
        except PermissionDenied as exc:
            raise PermissionDeniedError(str(exc), status=exc.status) from exc
        data: dict[str, Any] = json.loads(response.body)
        notes = [dict(note) for note in data.get("notes") or ()]
        self._record_fetch(response.body, hashlib.sha256(response.body).hexdigest())
        for note in notes:
            note.setdefault("_venue_id", venue_from_invitation(self._invitation_of(note)))
            if note not in self._live_notes:
                self._live_notes.append(note)
            self.record_live_rights(str(note["id"]), checked_at=self._rights_checked_at)
        return notes

    def notes_by_forum(self, forum_id: str) -> list[RawRecord]:
        if self._fetcher is not None:
            notes = self._get_notes({"forum": forum_id})
        else:
            notes = [note for note in self._load() if self._forum_of(note) == forum_id]
        return [self._raw(note) for note in notes]

    def notes_by_invitation(self, invitation: str, *, offset: int = 0) -> list[RawRecord]:
        if self._fetcher is not None:
            notes = self._get_notes(
                {"invitation": invitation, "offset": str(offset), "limit": str(PAGE_SIZE)}
            )
        else:
            notes = [note for note in self._load() if self._invitation_of(note) == invitation]
        return [self._raw(note) for note in notes]

    def venues(self) -> list[str]:
        return sorted({str(note["_venue_id"]) for note in self._load() if note.get("_venue_id")})

    @staticmethod
    def detect_api_generation(note: Mapping[str, Any]) -> int:
        content = note.get("content") or {}
        if "invitations" in note:
            return 2
        if any(isinstance(value, dict) and "value" in value for value in content.values()):
            return 2
        return 1

    @staticmethod
    def _unwrap(content: Mapping[str, Any]) -> dict[str, Any]:
        return {
            key: value["value"] if isinstance(value, dict) and "value" in value else value
            for key, value in content.items()
        }

    @staticmethod
    def _sort_time(note: Mapping[str, Any]) -> int:
        for field in ("tmdate", "mdate", "pdate", "tcdate", "cdate"):
            value = note.get(field)
            if isinstance(value, int):
                return value
        return 0

    @classmethod
    def _revision(cls, note: Mapping[str, Any]) -> str:
        if "version" in note:
            return str(note["version"])
        return str(cls._sort_time(note))

    @staticmethod
    def _parent(note: Mapping[str, Any]) -> str | None:
        parent = note.get("parentId") or note.get("replyto")
        return str(parent) if parent else None

    @staticmethod
    def _invitation_of(note: Mapping[str, Any]) -> str | None:
        if "invitation" in note:
            return str(note["invitation"])
        invitations = note.get("invitations")
        if isinstance(invitations, list) and invitations:
            return str(invitations[0])
        return None

    @staticmethod
    def _forum_of(note: Mapping[str, Any]) -> str:
        return str(note.get("forum") or note["id"])

    @staticmethod
    def is_official_decision(invitation: str | None) -> bool:
        """A decision note comes from the venue itself, not from the dataset label."""
        return invitation is not None and OFFICIAL_DECISION_INVITATION.search(invitation) is not None

    def _raw(self, note: Mapping[str, Any]) -> RawRecord:
        clean = {key: value for key, value in note.items() if not key.startswith("_")}
        payload = json.dumps(clean, sort_keys=True).encode()
        return RawRecord(
            external_id=str(note["id"]),
            revision=self._revision(note),
            payload=payload,
            url=f"https://openreview.net/forum?id={note.get('forum') or note['id']}",
        )

    def _root_notes(self) -> dict[str, dict[str, Any]]:
        roots: dict[str, dict[str, Any]] = {}
        for note in self._load():
            if self._parent(note) is not None:
                continue
            existing = roots.get(str(note["id"]))
            if existing is None or self._sort_time(note) > self._sort_time(existing):
                roots[str(note["id"])] = note
        return roots

    def available_versions(self, external_id: str) -> list[str]:
        if self._fetcher is not None:
            notes = self._get_notes({"id": external_id})
        else:
            notes = [note for note in self._load() if str(note["id"]) == external_id]
        ordered = sorted(notes, key=self._sort_time)
        return [self._revision(note) for note in ordered]

    async def discover(self, cursor: str | None = None) -> DiscoveryPage:
        if self._fetcher is not None:
            return self._discover_live(cursor)
        effective_cursor = cursor if cursor is not None else self.resume_cursor()
        forum_ids = sorted(self._root_notes())
        start = int(effective_cursor) if effective_cursor else 0
        page = forum_ids[start : start + PAGE_SIZE]
        next_cursor = str(start + PAGE_SIZE) if start + PAGE_SIZE < len(forum_ids) else None
        self._record_fetch(self._fingerprint().encode(), self._fingerprint())
        self._cursor = next_cursor
        return DiscoveryPage(
            cursor=effective_cursor,
            next_cursor=next_cursor,
            external_ids=tuple(page),
            upstream_revision=self.upstream_revision,
            retrieved_at=self.retrieved_at,
            payload_digest=self.payload_digest,
        )

    def _discover_live(self, cursor: str | None) -> DiscoveryPage:
        if self._invitation_id is None:
            raise ValueError("live OpenReview discovery needs an invitation")
        effective_cursor = cursor if cursor is not None else self.resume_cursor()
        offset = int(effective_cursor) if effective_cursor else 0
        notes = self._get_notes(
            {
                "invitation": self._invitation_id,
                "offset": str(offset),
                "limit": str(PAGE_SIZE),
            }
        )
        next_cursor = str(offset + PAGE_SIZE) if len(notes) == PAGE_SIZE else None
        self._cursor = next_cursor
        return DiscoveryPage(
            cursor=effective_cursor,
            next_cursor=next_cursor,
            external_ids=tuple(dict.fromkeys(str(note["id"]) for note in notes)),
            upstream_revision=self.upstream_revision,
            retrieved_at=self.retrieved_at,
            payload_digest=self.payload_digest,
        )

    async def fetch_metadata(self, external_id: str) -> RawRecord:
        if self._fetcher is not None:
            notes = self._get_notes({"id": external_id})
            if not notes:
                raise VersionUnavailableError(f"note {external_id} was not returned by OpenReview")
            return self._raw(max(notes, key=self._sort_time))
        notes = [note for note in self._load() if str(note["id"]) == external_id]
        if not notes:
            raise VersionUnavailableError(f"note {external_id} not found in pinned payloads")
        note = max(notes, key=self._sort_time)
        return self._raw(note)

    async def fetch_version(self, external_id: str, revision: str) -> RawRecord:
        if self._fetcher is not None:
            notes = self._get_notes({"id": external_id})
        else:
            notes = self._load()
        for note in notes:
            if str(note["id"]) == external_id and self._revision(note) == revision:
                return self._raw(note)
        raise VersionUnavailableError(
            f"note {external_id} has no revision {revision}; never substituting another"
        )

    async def list_replies(self, forum_id: str) -> list[RawRecord]:
        if self._fetcher is not None:
            notes = self._get_notes({"forum": forum_id})
        else:
            notes = self._load()
        return [self._raw(note) for note in self._ordered_replies(notes, forum_id)]

    def _ordered_replies(
        self, notes: list[dict[str, Any]], forum_id: str
    ) -> list[dict[str, Any]]:
        by_parent: dict[str, list[dict[str, Any]]] = {}
        for note in notes:
            parent = self._parent(note)
            if parent is not None and note.get("public", True):
                by_parent.setdefault(parent, []).append(note)
        for children in by_parent.values():
            children.sort(key=lambda note: (self._sort_time(note), str(note["id"])))

        ordered: list[dict[str, Any]] = []

        def visit(note_id: str) -> None:
            for child in by_parent.get(note_id, []):
                ordered.append(child)
                visit(str(child["id"]))

        visit(forum_id)
        return ordered

    async def normalize(self, raw: RawRecord) -> NormalizedRecord:
        note = json.loads(raw.payload)
        generation = self.detect_api_generation(note)
        content = self._unwrap(note.get("content") or {})
        decision = content.get("decision")
        venue_string = content.get("venue")
        official = decision is not None and self.is_official_decision(self._invitation_of(note))
        normalized_decision, label_source = normalize_decision(
            str(decision) if decision is not None else None,
            has_reviews=generation in (1, 2),
            venue_verified=official,
        )
        decision_note = (
            content.get("metareview") or content.get("comment") or content.get("decision_note")
        )
        authors = content.get("authors") or ()
        return NormalizedRecord(
            source=self.source_name,
            external_id=str(note["id"]),
            revision=raw.revision,
            title=content.get("title"),
            authors=tuple(str(author) for author in authors),
            public_time=_as_utc(note.get("pdate") or note.get("tcdate") or note.get("cdate")),
            created_time=_as_utc(note.get("cdate")),
            published_time=_as_utc(note.get("pdate")),
            modified_time=_as_utc(note.get("mdate") or note.get("tmdate")),
            forum=self._forum_of(note),
            parent_id=self._parent(note),
            invitation=self._invitation_of(note),
            decision=str(decision) if decision is not None else None,
            decision_note=str(decision_note) if decision_note is not None else None,
            normalized_decision=normalized_decision,
            label_source=label_source,
            venue=str(venue_string) if venue_string is not None else None,
            year=venue_year(self._invitation_of(note)),
            url=raw.url,
            fields={
                "api_generation": generation,
                "venue_id": note.get("_venue_id"),
                "number": note.get("number"),
            },
        )

    def checkpoint(self) -> Checkpoint:
        return self._with_live_rights(super().checkpoint())
