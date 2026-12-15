"""IN-04 OpenAlex adapter (spec section 4.1).

Looks up DOI, title variants, author overlap and references, records the
retrieval date and query, and uses citation links for candidate discovery
only. Present-day citation counts are excluded from historical ranking.
"""

from __future__ import annotations

import hashlib
from datetime import datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from app.ingest.adapter import (
    BaseAdapter,
    CheckpointStore,
    DiscoveryPage,
    NormalizedRecord,
    RawRecord,
    payload_files,
)
from app.ingest.retry import SourceError, VersionUnavailableError
from app.ingest.rights_matrix import RightsMatrix


class WorkNotFoundError(SourceError):
    def __init__(self, message: str) -> None:
        super().__init__("work_not_found", message)


class Author(BaseModel):
    display_name: str


class Authorship(BaseModel):
    author: Author


class CitationYear(BaseModel):
    year: int
    cited_by_count: int


class OpenAlexWork(BaseModel):
    id: str
    doi: str | None = None
    display_name: str
    title_variants: tuple[str, ...] = ()
    publication_year: int
    authorships: tuple[Authorship, ...] = ()
    referenced_works: tuple[str, ...] = ()
    cited_by_count: int | None = None
    counts_by_year: tuple[CitationYear, ...] = ()

    @property
    def author_names(self) -> tuple[str, ...]:
        return tuple(authorship.author.display_name for authorship in self.authorships)

    @property
    def all_titles(self) -> tuple[str, ...]:
        return (self.display_name, *self.title_variants)


class CitationLink(BaseModel):
    target_id: str
    use: Literal["discovery_only"] = "discovery_only"


class OpenAlexMatch(BaseModel):
    work_id: str
    matched_by: tuple[str, ...]
    title_variants: tuple[str, ...] = ()
    author_overlap: tuple[str, ...] = ()
    references: tuple[str, ...] = ()


class RetrievalRecord(BaseModel):
    source: str
    query: str
    retrieved_at: datetime


def _normalize_doi(value: str) -> str:
    cleaned = value.strip().lower()
    for prefix in ("https://doi.org/", "http://doi.org/", "doi:"):
        cleaned = cleaned.removeprefix(prefix)
    return cleaned


class OpenAlexAdapter(BaseAdapter):
    source_id = "IN-04"
    source_name = "openalex"
    adapter_version = "1.0.0"

    def __init__(
        self,
        root: Path,
        *,
        query: str = "",
        checkpoints: CheckpointStore | None = None,
        rights: RightsMatrix | None = None,
    ) -> None:
        super().__init__(checkpoints=checkpoints, rights=rights)
        self._root = root
        self._default_query = query
        self._last_query = query

    def _works(self) -> list[OpenAlexWork]:
        return [
            OpenAlexWork.model_validate_json(path.read_bytes())
            for path in payload_files(self._root)
        ]

    def _work(self, work_id: str) -> OpenAlexWork:
        for work in self._works():
            if work.id == work_id:
                return work
        raise WorkNotFoundError(f"work {work_id} is not in the pinned payloads")

    def lookup(
        self,
        *,
        doi: str | None = None,
        title: str | None = None,
        authors: tuple[str, ...] = (),
    ) -> OpenAlexMatch:
        if doi is None and title is None:
            raise ValueError("lookup needs a DOI or a title")
        wanted_doi = _normalize_doi(doi) if doi is not None else None
        wanted_title = title.strip().casefold() if title is not None else None

        candidates = self._works()
        matched_by: list[str] = []
        if wanted_doi is not None:
            candidates = [
                work for work in candidates if work.doi and _normalize_doi(work.doi) == wanted_doi
            ]
            matched_by.append("doi")
        if wanted_title is not None:
            candidates = [
                work
                for work in candidates
                if any(variant.casefold() == wanted_title for variant in work.all_titles)
            ]
            matched_by.append("title")
        if not candidates:
            raise WorkNotFoundError(f"no work matches doi={doi!r} title={title!r}")

        work = candidates[0]
        overlap = tuple(name for name in authors if name in work.author_names)
        return OpenAlexMatch(
            work_id=work.id,
            matched_by=tuple(matched_by),
            title_variants=work.all_titles,
            author_overlap=overlap,
            references=work.referenced_works,
        )

    def citation_links(self, work_id: str) -> tuple[CitationLink, ...]:
        return tuple(CitationLink(target_id=ref) for ref in self._work(work_id).referenced_works)

    def historical_view(self, work_id: str) -> OpenAlexWork:
        return self._work(work_id).model_copy(update={"cited_by_count": None, "counts_by_year": ()})

    def last_retrieval(self) -> RetrievalRecord:
        return RetrievalRecord(
            source=self.source_name, query=self._last_query, retrieved_at=self.retrieved_at
        )

    async def discover(self, cursor: str | None = None, query: str | None = None) -> DiscoveryPage:
        effective_query = query if query is not None else self._default_query
        self._last_query = effective_query
        tokens = [token for token in effective_query.casefold().split() if token]
        works = [
            work
            for work in self._works()
            if not tokens
            or all(token in " ".join(work.all_titles).casefold() for token in tokens)
        ]
        work_ids = tuple(sorted(work.id for work in works))
        payload = b"".join(path.read_bytes() for path in payload_files(self._root))
        self._record_fetch(payload, hashlib.sha256(payload).hexdigest())
        self._cursor = None
        return DiscoveryPage(
            cursor=cursor,
            next_cursor=None,
            external_ids=work_ids,
            upstream_revision=self.upstream_revision,
            retrieved_at=self.retrieved_at,
            payload_digest=self.payload_digest,
        )

    async def fetch_metadata(self, external_id: str) -> RawRecord:
        work = self._work(external_id)
        return RawRecord(
            external_id=work.id,
            revision="1",
            payload=work.model_dump_json().encode(),
            url=work.id,
        )

    async def fetch_version(self, external_id: str, revision: str) -> RawRecord:
        if revision != "1":
            raise VersionUnavailableError(f"OpenAlex work {external_id} has no revision {revision}")
        return await self.fetch_metadata(external_id)

    async def normalize(self, raw: RawRecord) -> NormalizedRecord:
        work = OpenAlexWork.model_validate_json(raw.payload)
        return NormalizedRecord(
            source=self.source_name,
            external_id=work.id,
            revision=raw.revision,
            title=work.display_name,
            authors=work.author_names,
            year=work.publication_year,
            url=work.id,
            fields={
                "doi": work.doi,
                "query": self._last_query,
                "retrieved_at": self.retrieved_at.isoformat(),
                "references": list(work.referenced_works),
            },
        )


__all__ = [
    "CitationLink",
    "CitationYear",
    "OpenAlexAdapter",
    "OpenAlexMatch",
    "OpenAlexWork",
    "RetrievalRecord",
    "WorkNotFoundError",
]
