"""IN-03 arXiv adapter (spec section 4.1).

The base identifier and version suffix are preserved, every eligible revision
resolves to its own payload, and the newest PDF is never substituted for an
older version.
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
    CheckpointStore,
    DiscoveryPage,
    NormalizedRecord,
    RawRecord,
)
from app.ingest.retry import VersionUnavailableError
from app.ingest.rights_matrix import RightsMatrix

ATOM = "{http://www.w3.org/2005/Atom}"
IDENTIFIER = re.compile(r"^(?P<base>\d{4}\.\d{4,5})(?P<version>v\d+)?$")
PAGE_SIZE = 10


def parse_identifier(value: str) -> tuple[str, str | None]:
    match = IDENTIFIER.match(value.strip())
    if match is None:
        raise ValueError(f"not an arXiv identifier: {value!r}")
    return match.group("base"), match.group("version")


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


class ArxivAdapter(BaseAdapter):
    source_id = "IN-03"
    source_name = "arxiv"
    adapter_version = "1.0.0"

    def __init__(
        self,
        root: Path,
        *,
        checkpoints: CheckpointStore | None = None,
        rights: RightsMatrix | None = None,
    ) -> None:
        super().__init__(checkpoints=checkpoints, rights=rights)
        self._root = root

    def _index(self) -> dict[str, list[int]]:
        data: dict[str, list[int]] = json.loads((self._root / "versions.json").read_bytes())
        return data

    def available_versions(self, base_id: str) -> list[str]:
        versions = self._index().get(base_id)
        if not versions:
            raise VersionUnavailableError(f"{base_id} has no recorded versions")
        return [f"v{version}" for version in versions]

    def _parse(self, base_id: str, version: str) -> ArxivEntry:
        path = self._root / f"{base_id}{version}.xml"
        if not path.exists():
            raise VersionUnavailableError(
                f"{base_id}{version} is not in the pinned payloads; newest version is not used"
            )
        entry = ElementTree.parse(path).getroot().find(f"{ATOM}entry")
        if entry is None:
            raise VersionUnavailableError(f"{path.name} contains no entry")
        identifier = entry.findtext(f"{ATOM}id", default="")
        parsed_base, parsed_version = parse_identifier(identifier.rsplit("/", 1)[-1])
        if parsed_base != base_id or parsed_version != version:
            raise VersionUnavailableError(
                f"{path.name} carries {parsed_base}{parsed_version}, not the requested version"
            )
        links = {link.get("title") or link.get("rel"): link.get("href") for link in entry.findall(f"{ATOM}link")}
        return ArxivEntry(
            base_id=parsed_base,
            version=version,
            title=" ".join((entry.findtext(f"{ATOM}title") or "").split()),
            authors=tuple(
                name.text or "" for name in entry.findall(f"{ATOM}author/{ATOM}name")
            ),
            summary=" ".join((entry.findtext(f"{ATOM}summary") or "").split()),
            published=datetime.fromisoformat(entry.findtext(f"{ATOM}published") or ""),
            updated=datetime.fromisoformat(entry.findtext(f"{ATOM}updated") or ""),
            abs_url=links.get("alternate") or identifier,
            pdf_url=links.get("pdf"),
        )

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
        effective_cursor = cursor if cursor is not None else self.resume_cursor()
        base_ids = sorted(self._index())
        start = int(effective_cursor) if effective_cursor else 0
        page = base_ids[start : start + PAGE_SIZE]
        next_cursor = str(start + PAGE_SIZE) if start + PAGE_SIZE < len(base_ids) else None
        index_bytes = (self._root / "versions.json").read_bytes()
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

    async def fetch_metadata(self, external_id: str) -> RawRecord:
        versions = self.available_versions(external_id)
        return self._raw(self._parse(external_id, versions[-1]))

    async def fetch_version(self, external_id: str, revision: str) -> RawRecord:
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
