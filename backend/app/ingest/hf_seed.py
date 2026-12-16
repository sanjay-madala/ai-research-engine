"""IN-01 Hugging Face seed adapter (spec section 4.1).

The manifest is read before any payload, unique forum IDs and counts are
compared against it, file hashes are verified before parsing, and code
downloads stay deferred until a forum is selected.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

from pydantic import BaseModel, Field

from app.ingest.adapter import (
    BaseAdapter,
    Checkpoint,
    CheckpointStore,
    DiscoveryPage,
    NormalizedRecord,
    RawRecord,
)
from app.ingest.coverage import normalize_decision
from app.ingest.http import HttpFetcher, LiveSourceSettings
from app.ingest.http_client import LiveRightsRecorder, PermissionDeniedError, resolve_settings
from app.ingest.retry import (
    ManifestMismatchError,
    SourceIntegrityError,
    VersionUnavailableError,
)
from app.ingest.rights_matrix import RightsMatrix

PAGE_SIZE = 2


class DatasetFile(BaseModel):
    path: str
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    records: int = Field(ge=0)


class CodeFile(BaseModel):
    forum_id: str
    path: str


class DatasetCard(BaseModel):
    dataset: str
    revision: str
    unique_forum_ids: int = Field(ge=0)
    record_count: int = Field(ge=0)
    files: tuple[DatasetFile, ...] = ()
    code_files: tuple[CodeFile, ...] = ()


class SeedReview(BaseModel):
    forum_id: str
    review_id: str
    title: str
    authors: tuple[str, ...] = ()
    year: int
    domain: str
    decision: str
    rating: int
    summary: str


class HuggingFaceSeedAdapter(LiveRightsRecorder, BaseAdapter):
    source_id = "IN-01"
    source_name = "hf_seed"
    adapter_version = "1.0.0"

    def __init__(
        self,
        root: Path | None = None,
        *,
        fetcher: HttpFetcher | None = None,
        settings: LiveSourceSettings | None = None,
        seed_url: str | None = None,
        rights_checked_at: datetime | None = None,
        checkpoints: CheckpointStore | None = None,
        rights: RightsMatrix | None = None,
    ) -> None:
        super().__init__(checkpoints=checkpoints, rights=rights)
        if root is None and fetcher is None:
            raise ValueError("HuggingFaceSeedAdapter needs a payload root or a live fetcher")
        if fetcher is not None and seed_url is None:
            raise ValueError("live HuggingFaceSeedAdapter needs the dataset seed_url")
        self._root = root
        self._fetcher = fetcher
        self._settings = resolve_settings(settings, fetcher)
        self._seed_url = seed_url
        self._rights_checked_at = rights_checked_at
        self._manifest_cache: bytes | None = None
        self._selected: set[str] = set()

    @property
    def is_live(self) -> bool:
        return self._fetcher is not None

    def _fixture_root(self) -> Path:
        if self._root is None:
            raise ValueError("recorded payloads are not available in live mode")
        return self._root

    def _read_bytes(self, relative: str) -> bytes:
        if self._fetcher is None:
            return (self._fixture_root() / relative).read_bytes()
        if self._seed_url is None:
            raise ValueError("live HuggingFaceSeedAdapter needs the dataset seed_url")
        response = self._fetcher.get(f"{self._seed_url}/{relative}")
        self._record_fetch(response.body, hashlib.sha256(response.body).hexdigest())
        self.record_live_rights(relative, checked_at=self._rights_checked_at)
        return response.body

    def _manifest_bytes(self) -> bytes:
        if self._manifest_cache is None:
            self._manifest_cache = self._read_bytes("dataset_card.json")
        return self._manifest_cache

    def manifest(self) -> DatasetCard:
        card = DatasetCard.model_validate_json(self._manifest_bytes())
        if self._fetcher is not None:
            self._require_pinned_revision(card)
            self._record_fetch(self._manifest_bytes(), card.revision)
        return card

    def _require_pinned_revision(self, card: DatasetCard) -> None:
        seed_url = self._seed_url or ""
        if f"/resolve/{card.revision}" not in urlparse(seed_url).path:
            raise ManifestMismatchError(
                f"seed_url {seed_url!r} is not pinned to the manifest revision {card.revision!r}"
            )

    def _verified_bytes(self, relative: str, expected_sha256: str) -> bytes:
        data = self._read_bytes(relative)
        actual = hashlib.sha256(data).hexdigest()
        if actual != expected_sha256:
            raise SourceIntegrityError(
                f"digest mismatch for {relative}: {actual} != {expected_sha256}"
            )
        return data

    def _reviews(self) -> list[SeedReview]:
        card = self.manifest()
        reviews: list[SeedReview] = []
        for file in card.files:
            data = self._verified_bytes(file.path, file.sha256)
            parsed = [
                SeedReview.model_validate_json(line) for line in data.splitlines() if line.strip()
            ]
            if len(parsed) != file.records:
                raise ManifestMismatchError(
                    f"{file.path}: manifest says {file.records} records, found {len(parsed)}"
                )
            reviews.extend(parsed)
        return reviews

    def _dataset_url(self, relative: str) -> str:
        if self._seed_url is not None:
            return f"{self._seed_url}/{relative}"
        card = self.manifest()
        return (
            f"https://huggingface.co/datasets/{card.dataset}"
            f"/resolve/{card.revision}/{relative}"
        )

    async def discover(self, cursor: str | None = None) -> DiscoveryPage:
        card = self.manifest()
        reviews = self._reviews()
        forum_ids = sorted({review.forum_id for review in reviews})
        if len(forum_ids) != card.unique_forum_ids:
            raise ManifestMismatchError(
                f"manifest says {card.unique_forum_ids} unique forum IDs, found {len(forum_ids)}"
            )
        if len(reviews) != card.record_count:
            raise ManifestMismatchError(
                f"manifest says {card.record_count} records, found {len(reviews)}"
            )
        effective_cursor = cursor if cursor is not None else self.resume_cursor()
        start = int(effective_cursor) if effective_cursor else 0
        page = forum_ids[start : start + PAGE_SIZE]
        next_cursor = str(start + PAGE_SIZE) if start + PAGE_SIZE < len(forum_ids) else None
        self._record_fetch(self._manifest_bytes(), card.revision)
        self._cursor = next_cursor
        return DiscoveryPage(
            cursor=effective_cursor,
            next_cursor=next_cursor,
            external_ids=tuple(page),
            upstream_revision=card.revision,
            retrieved_at=self.retrieved_at,
            payload_digest=self.payload_digest,
        )

    async def fetch_metadata(self, external_id: str) -> RawRecord:
        card = self.manifest()
        matching = [review for review in self._reviews() if review.forum_id == external_id]
        if not matching:
            raise VersionUnavailableError(f"forum {external_id} is not in the pinned dataset")
        payload = json.dumps(
            {
                "forum_id": external_id,
                "title": matching[0].title,
                "authors": list(matching[0].authors),
                "year": matching[0].year,
                "domain": matching[0].domain,
                "decision": matching[0].decision,
                "reviews": [review.model_dump() for review in matching],
            },
            sort_keys=True,
        ).encode()
        return RawRecord(
            external_id=external_id,
            revision=card.revision,
            payload=payload,
            url=self._dataset_url(card.files[0].path),
        )

    async def fetch_version(self, external_id: str, revision: str) -> RawRecord:
        card = self.manifest()
        if revision != card.revision:
            raise VersionUnavailableError(
                f"revision {revision} is not pinned; this adapter serves {card.revision}"
            )
        return await self.fetch_metadata(external_id)

    async def normalize(self, raw: RawRecord) -> NormalizedRecord:
        data = json.loads(raw.payload)
        decision, label_source = normalize_decision(
            data["decision"], has_reviews=True, venue_verified=False
        )
        return NormalizedRecord(
            source=self.source_name,
            external_id=raw.external_id,
            revision=raw.revision,
            title=data["title"],
            authors=tuple(data["authors"]),
            forum=data["forum_id"],
            decision=data["decision"],
            normalized_decision=decision,
            label_source=label_source,
            year=data["year"],
            url=raw.url,
            fields={
                "domain": data["domain"],
                "review_ids": [review["review_id"] for review in data["reviews"]],
                "ratings": [review["rating"] for review in data["reviews"]],
                "code_available": any(
                    code.forum_id == raw.external_id for code in self.manifest().code_files
                ),
            },
        )

    def pending_code_downloads(self) -> tuple[str, ...]:
        card = self.manifest()
        return tuple(
            sorted(
                code.forum_id for code in card.code_files if code.forum_id not in self._selected
            )
        )

    def select(self, forum_ids: tuple[str, ...]) -> None:
        self._selected.update(forum_ids)

    async def fetch_code(self, forum_id: str) -> RawRecord:
        if forum_id not in self._selected:
            raise PermissionDeniedError(
                f"code download for {forum_id} is deferred until the forum is selected"
            )
        card = self.manifest()
        for code in card.code_files:
            if code.forum_id == forum_id:
                url = self._dataset_url(code.path)
                payload = json.dumps({"forum_id": forum_id, "url": url}, sort_keys=True).encode()
                return RawRecord(
                    external_id=forum_id,
                    revision=card.revision,
                    payload=payload,
                    content_type="application/zip",
                    url=url,
                )
        raise VersionUnavailableError(f"no code artefact recorded for {forum_id}")

    def checkpoint(self) -> Checkpoint:
        return self._with_live_rights(super().checkpoint())
