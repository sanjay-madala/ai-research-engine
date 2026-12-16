"""IN-03 arXiv adapter (spec section 4.1).

The base identifier and version suffix are preserved, every eligible revision
resolves to its own payload, and the newest PDF is never substituted for an
older version. Recorded Atom payloads are the default; with a live fetcher the
same parsing speaks to the arXiv Atom API, one request per version.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime
from pathlib import Path
from xml.etree import ElementTree

from pydantic import BaseModel

from app.ingest.adapter import (
    BaseAdapter,
    Checkpoint,
    CheckpointStore,
    DiscoveryPage,
    NormalizedRecord,
    RawRecord,
)
from app.ingest.http import HttpFetcher, LiveSourceSettings
from app.ingest.http_client import LiveRightsRecorder, resolve_settings
from app.ingest.retry import VersionUnavailableError
from app.ingest.rights_matrix import RightsMatrix

ATOM = "{http://www.w3.org/2005/Atom}"
NEW_STYLE = r"\d{4}\.\d{4,5}"
LEGACY_STYLE = r"[a-zA-Z][a-zA-Z-]*(?:\.[a-zA-Z]{2})?/\d{7}"
IDENTIFIER = re.compile(rf"^(?P<base>{NEW_STYLE}|{LEGACY_STYLE})(?P<version>v\d+)?$")
PAGE_SIZE = 10


def parse_identifier(value: str) -> tuple[str, str | None]:
    match = IDENTIFIER.match(value.strip())
    if match is None:
        raise ValueError(f"not an arXiv identifier: {value!r}")
    return match.group("base"), match.group("version")


def identifier_from_url(value: str) -> str:
    """The identifier part of an arXiv URL; legacy ids keep their archive prefix."""
    _, marker, tail = value.partition("/abs/")
    if marker and tail:
        return tail
    return value.rsplit("/", 1)[-1]


class ArxivEntry(BaseModel):
    base_id: str
    version: str
    title: str
    authors: tuple[str, ...]
    summary: str
    published: datetime
    updated: datetime
    abs_url: str
    pdf_url: str | None


class ArxivAdapter(LiveRightsRecorder, BaseAdapter):
    source_id = "IN-03"
    source_name = "arxiv"
    adapter_version = "1.0.0"

    def __init__(
        self,
        root: Path | None = None,
        *,
        fetcher: HttpFetcher | None = None,
        settings: LiveSourceSettings | None = None,
        query: str = "",
        rights_checked_at: datetime | None = None,
        checkpoints: CheckpointStore | None = None,
        rights: RightsMatrix | None = None,
    ) -> None:
        super().__init__(checkpoints=checkpoints, rights=rights)
        if root is None and fetcher is None:
            raise ValueError("ArxivAdapter needs a payload root or a live fetcher")
        self._root = root
        self._fetcher = fetcher
        self._settings = resolve_settings(settings, fetcher)
        self._query = query
        self._rights_checked_at = rights_checked_at

    @property
    def is_live(self) -> bool:
        return self._fetcher is not None

    def _fixture_root(self) -> Path:
        if self._root is None:
            raise ValueError("recorded payloads are not available in live mode")
        return self._root

    def _index(self) -> dict[str, list[int]]:
        data: dict[str, list[int]] = json.loads(
            (self._fixture_root() / "versions.json").read_bytes()
        )
        return data

    def available_versions(self, base_id: str) -> list[str]:
        if self._fetcher is not None:
            return [self._fetch_entry(base_id, None).version]
        versions = self._index().get(base_id)
        if not versions:
            raise VersionUnavailableError(f"{base_id} has no recorded versions")
        return [f"v{version}" for version in versions]

    @staticmethod
    def _entry(
        element: ElementTree.Element,
        *,
        expected_base: str | None = None,
        expected_version: str | None = None,
    ) -> ArxivEntry:
        identifier = element.findtext(f"{ATOM}id", default="")
        parsed_base, parsed_version = parse_identifier(identifier_from_url(identifier))
        if expected_base is not None and parsed_base != expected_base:
            raise VersionUnavailableError(
                f"arXiv returned {parsed_base}, not the requested {expected_base}"
            )
        if expected_version is not None and parsed_version != expected_version:
            raise VersionUnavailableError(
                f"arXiv returned {parsed_base}{parsed_version or ''}, "
                f"not the requested {parsed_base}{expected_version}; "
                "the newest version is never substituted"
            )
        version = parsed_version if parsed_version is not None else expected_version
        if version is None:
            raise VersionUnavailableError(f"arXiv entry {identifier} carries no version suffix")
        links = {
            link.get("title") or link.get("rel"): link.get("href")
            for link in element.findall(f"{ATOM}link")
        }
        return ArxivEntry(
            base_id=parsed_base,
            version=version,
            title=" ".join((element.findtext(f"{ATOM}title") or "").split()),
            authors=tuple(
                name.text or "" for name in element.findall(f"{ATOM}author/{ATOM}name")
            ),
            summary=" ".join((element.findtext(f"{ATOM}summary") or "").split()),
            published=datetime.fromisoformat(element.findtext(f"{ATOM}published") or ""),
            updated=datetime.fromisoformat(element.findtext(f"{ATOM}updated") or ""),
            abs_url=links.get("alternate") or identifier,
            pdf_url=links.get("pdf"),
        )

    @classmethod
    def _entries(cls, body: bytes) -> list[ArxivEntry]:
        feed = ElementTree.fromstring(body)
        return [cls._entry(element) for element in feed.findall(f"{ATOM}entry")]

    @classmethod
    def _feed_entry(
        cls, body: bytes, *, expected_base: str, expected_version: str | None
    ) -> ArxivEntry:
        feed = ElementTree.fromstring(body)
        element = feed.find(f"{ATOM}entry")
        if element is None:
            raise VersionUnavailableError(
                f"arXiv API returned no entry for {expected_base}{expected_version or ''}"
            )
        return cls._entry(
            element, expected_base=expected_base, expected_version=expected_version
        )

    def _fetch_entry(self, base_id: str, version: str | None) -> ArxivEntry:
        fetcher = self._fetcher
        if fetcher is None:
            raise ValueError("no live fetcher configured")
        identifier = f"{base_id}{version}" if version is not None else base_id
        response = fetcher.get(self._settings.arxiv_base_url, params={"id_list": identifier})
        entry = self._feed_entry(response.body, expected_base=base_id, expected_version=version)
        self._record_fetch(
            response.body,
            f"arXiv:{entry.base_id}{entry.version}",
        )
        self.record_live_rights(
            f"{entry.base_id}{entry.version}", checked_at=self._rights_checked_at
        )
        return entry

    def _parse(self, base_id: str, version: str) -> ArxivEntry:
        path = self._fixture_root() / f"{base_id}{version}.xml"
        if not path.exists():
            raise VersionUnavailableError(
                f"{base_id}{version} is not in the pinned payloads; newest version is not used"
            )
        entry = self._feed_entry(
            path.read_bytes(), expected_base=base_id, expected_version=version
        )
        return entry

    def _raw(self, entry: ArxivEntry) -> RawRecord:
        payload = json.dumps(
            {
                "base_id": entry.base_id,
                "version": entry.version,
                "title": entry.title,
                "authors": list(entry.authors),
                "summary": entry.summary,
                "published": entry.published.isoformat(),
                "updated": entry.updated.isoformat(),
                "abs_url": entry.abs_url,
                "pdf_url": entry.pdf_url,
            },
            sort_keys=True,
        ).encode()
        return RawRecord(
            external_id=entry.base_id,
            revision=entry.version,
            payload=payload,
            url=entry.abs_url,
        )

    async def discover(self, cursor: str | None = None) -> DiscoveryPage:
        if self._fetcher is not None:
            return self._discover_live(cursor)
        effective_cursor = cursor if cursor is not None else self.resume_cursor()
        base_ids = sorted(self._index())
        start = int(effective_cursor) if effective_cursor else 0
        page = base_ids[start : start + PAGE_SIZE]
        next_cursor = str(start + PAGE_SIZE) if start + PAGE_SIZE < len(base_ids) else None
        index_bytes = (self._fixture_root() / "versions.json").read_bytes()
        self._record_fetch(index_bytes, hashlib.sha256(index_bytes).hexdigest())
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
        fetcher = self._fetcher
        if fetcher is None:
            raise ValueError("no live fetcher configured")
        if not self._query:
            raise ValueError("live arXiv discovery needs a query")
        effective_cursor = cursor if cursor is not None else self.resume_cursor()
        start = int(effective_cursor) if effective_cursor else 0
        response = fetcher.get(
            self._settings.arxiv_base_url,
            params={
                "search_query": f"all:{self._query}",
                "start": str(start),
                "max_results": str(PAGE_SIZE),
            },
        )
        entries = self._entries(response.body)
        for entry in entries:
            self.record_live_rights(
                f"{entry.base_id}{entry.version}", checked_at=self._rights_checked_at
            )
        next_cursor = str(start + PAGE_SIZE) if len(entries) == PAGE_SIZE else None
        digest = hashlib.sha256(response.body).hexdigest()
        self._record_fetch(response.body, digest, next_cursor)
        return DiscoveryPage(
            cursor=effective_cursor,
            next_cursor=next_cursor,
            external_ids=tuple(dict.fromkeys(entry.base_id for entry in entries)),
            upstream_revision=self.upstream_revision,
            retrieved_at=self.retrieved_at,
            payload_digest=self.payload_digest,
        )

    async def fetch_metadata(self, external_id: str) -> RawRecord:
        if self._fetcher is not None:
            return self._raw(self._fetch_entry(external_id, None))
        versions = self.available_versions(external_id)
        return self._raw(self._parse(external_id, versions[-1]))

    async def fetch_version(self, external_id: str, revision: str) -> RawRecord:
        if self._fetcher is not None:
            return self._raw(self._fetch_entry(external_id, revision))
        if revision not in self.available_versions(external_id):
            raise VersionUnavailableError(
                f"{external_id}{revision} is not a recorded version of {external_id}"
            )
        return self._raw(self._parse(external_id, revision))

    async def normalize(self, raw: RawRecord) -> NormalizedRecord:
        data = json.loads(raw.payload)
        published = datetime.fromisoformat(data["published"])
        return NormalizedRecord(
            source=self.source_name,
            external_id=data["base_id"],
            revision=data["version"],
            title=data["title"],
            authors=tuple(data["authors"]),
            public_time=published,
            year=published.year,
            url=data["abs_url"],
            fields={
                "base_id": data["base_id"],
                "version_suffix": data["version"],
                "pdf_url": data["pdf_url"],
                "summary": data["summary"],
            },
        )

    def checkpoint(self) -> Checkpoint:
        return self._with_live_rights(super().checkpoint())
