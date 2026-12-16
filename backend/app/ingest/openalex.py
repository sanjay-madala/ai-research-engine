"""IN-04 OpenAlex adapter (spec section 4.1).

Looks up DOI, title variants, author overlap and references, records the
retrieval date and query, and uses citation links for candidate discovery
only. Present-day citation counts are excluded from historical ranking.
Recorded work payloads are the default; with a live fetcher the adapter speaks
to the OpenAlex API using the ``mailto`` polite pool.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel

from app.ingest.adapter import (
    BaseAdapter,
    Checkpoint,
    CheckpointStore,
    DiscoveryPage,
    NormalizedRecord,
    RawRecord,
    payload_files,
)
from app.ingest.http import FetchError, HttpFetcher, LiveSourceSettings
from app.ingest.http_client import LiveRightsRecorder, resolve_settings
from app.ingest.retry import SourceError, VersionUnavailableError
from app.ingest.rights_matrix import RightsMatrix

PAGE_SIZE = 25
DOI_SHAPE = re.compile(r"^10\.\d{4,9}/\S+$")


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


def work_from_api(data: dict[str, Any]) -> OpenAlexWork:
    """Map an OpenAlex API work payload onto the shared work model."""
    variants = tuple(
        dict.fromkeys(
            value for value in (data.get("display_name"), data.get("title")) if value
        )
    )
    return OpenAlexWork(
        id=str(data["id"]),
        doi=data.get("doi"),
        display_name=str(data.get("display_name") or data.get("title") or ""),
        title_variants=variants,
        publication_year=int(data.get("publication_year") or 0),
        authorships=tuple(
            Authorship(author=Author(display_name=str(item["author"]["display_name"])))
            for item in data.get("authorships") or ()
        ),
        referenced_works=tuple(str(ref) for ref in data.get("referenced_works") or ()),
        cited_by_count=data.get("cited_by_count"),
        counts_by_year=tuple(
            CitationYear(year=int(item["year"]), cited_by_count=int(item["cited_by_count"]))
            for item in data.get("counts_by_year") or ()
        ),
    )


class OpenAlexAdapter(LiveRightsRecorder, BaseAdapter):
    source_id = "IN-04"
    source_name = "openalex"
    adapter_version = "1.0.0"

    def __init__(
        self,
        root: Path | None = None,
        *,
        query: str = "",
        fetcher: HttpFetcher | None = None,
        settings: LiveSourceSettings | None = None,
        mailto: str | None = None,
        rights_checked_at: datetime | None = None,
        checkpoints: CheckpointStore | None = None,
        rights: RightsMatrix | None = None,
    ) -> None:
        super().__init__(checkpoints=checkpoints, rights=rights)
        if root is None and fetcher is None:
            raise ValueError("OpenAlexAdapter needs a payload root or a live fetcher")
        self._root = root
        self._default_query = query
        self._last_query = query
        self._fetcher = fetcher
        self._settings = resolve_settings(settings, fetcher)
        self._mailto = mailto if mailto is not None else os.environ.get("SL_CONTACT_EMAIL")
        self._rights_checked_at = rights_checked_at

    @property
    def is_live(self) -> bool:
        return self._fetcher is not None

    def _fixture_root(self) -> Path:
        if self._root is None:
            raise ValueError("recorded payloads are not available in live mode")
        return self._root

    def _works(self) -> list[OpenAlexWork]:
        return [
            OpenAlexWork.model_validate_json(path.read_bytes())
            for path in payload_files(self._fixture_root())
        ]

    def _get_json(
        self, path: str, params: dict[str, str] | None = None
    ) -> tuple[dict[str, Any], bytes]:
        fetcher = self._fetcher
        if fetcher is None:
            raise ValueError("no live fetcher configured")
        merged = dict(params or {})
        if self._mailto:
            merged["mailto"] = self._mailto
        try:
            response = fetcher.get(
                f"{self._settings.openalex_base_url}{path}", params=merged or None
            )
        except FetchError as exc:
            if exc.status == 404:
                raise WorkNotFoundError(f"{path} was not found by OpenAlex") from exc
            raise
        data: dict[str, Any] = json.loads(response.body)
        return data, response.body

    def _record_live(self, work_id: str, query: str, body: bytes) -> None:
        self._last_query = query
        self._record_fetch(body, work_id)
        self.record_live_rights(work_id, checked_at=self._rights_checked_at)

    def _fetch_work(self, reference: str, *, query: str | None = None) -> OpenAlexWork:
        cleaned = reference.strip()
        normalized_doi = _normalize_doi(cleaned)
        if DOI_SHAPE.match(normalized_doi):
            path = f"/works/doi:{normalized_doi}"
        else:
            path = f"/works/{cleaned.rstrip('/').rsplit('/', 1)[-1]}"
        data, body = self._get_json(path)
        work = work_from_api(data)
        self._record_live(work.id, query if query is not None else f"work:{work.id}", body)
        return work

    def _search_works(self, query: str) -> list[OpenAlexWork]:
        data, body = self._get_json("/works", {"search": query, "per-page": str(PAGE_SIZE)})
        works = [work_from_api(item) for item in data.get("results") or ()]
        self._last_query = f"search:{query}"
        self._record_fetch(body, hashlib.sha256(body).hexdigest())
        for work in works:
            self.record_live_rights(work.id, checked_at=self._rights_checked_at)
        return works

    def _work(self, work_id: str) -> OpenAlexWork:
        if self._fetcher is not None:
            return self._fetch_work(work_id)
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
        if self._fetcher is not None:
            return self._lookup_live(doi=doi, title=title, authors=authors)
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

    def _lookup_live(
        self, *, doi: str | None, title: str | None, authors: tuple[str, ...]
    ) -> OpenAlexMatch:
        if doi is not None:
            work = self._fetch_work(doi, query=f"doi:{_normalize_doi(doi)}")
            matched_by = ("doi",)
        else:
            assert title is not None
            works = self._search_works(title)
            if not works:
                raise WorkNotFoundError(f"no work matches title={title!r}")
            work = works[0]
            matched_by = ("title",)
        overlap = tuple(name for name in authors if name in work.author_names)
        return OpenAlexMatch(
            work_id=work.id,
            matched_by=matched_by,
            title_variants=work.all_titles,
            author_overlap=overlap,
            references=work.referenced_works,
        )

    def citation_links(self, work_id: str) -> tuple[CitationLink, ...]:
        return tuple(CitationLink(target_id=ref) for ref in self._work(work_id).referenced_works)

    def historical_view(self, work_id: str) -> OpenAlexWork:
        return self._work(work_id).model_copy(
            update={"cited_by_count": None, "counts_by_year": ()}
        )

    def last_retrieval(self) -> RetrievalRecord:
        return RetrievalRecord(
            source=self.source_name, query=self._last_query, retrieved_at=self.retrieved_at
        )

    async def discover(self, cursor: str | None = None, query: str | None = None) -> DiscoveryPage:
        if self._fetcher is not None:
            return self._discover_live(cursor, query)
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
        payload = b"".join(path.read_bytes() for path in payload_files(self._fixture_root()))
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

    def _discover_live(self, cursor: str | None, query: str | None) -> DiscoveryPage:
        effective_query = query if query is not None else self._default_query
        effective_cursor = cursor if cursor is not None else self.resume_cursor()
        params = {"cursor": effective_cursor or "*", "per-page": str(PAGE_SIZE)}
        if effective_query:
            params["search"] = effective_query
        data, body = self._get_json("/works", params)
        results = data.get("results") or []
        meta: dict[str, Any] = data.get("meta") or {}
        next_cursor = meta.get("next_cursor")
        self._last_query = effective_query
        self._record_fetch(body, hashlib.sha256(body).hexdigest(), next_cursor)
        for work in results:
            if work.get("id"):
                self.record_live_rights(
                    str(work["id"]), checked_at=self._rights_checked_at
                )
        return DiscoveryPage(
            cursor=effective_cursor,
            next_cursor=str(next_cursor) if next_cursor else None,
            external_ids=tuple(str(work.get("id")) for work in results),
            upstream_revision=self.upstream_revision,
            retrieved_at=self.retrieved_at,
            payload_digest=self.payload_digest,
        )

    async def fetch_metadata(self, external_id: str) -> RawRecord:
        if self._fetcher is not None:
            work = self._fetch_work(external_id)
            return self._raw_work(work)
        work = self._work(external_id)
        return self._raw_work(work)

    def _raw_work(self, work: OpenAlexWork) -> RawRecord:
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


    def checkpoint(self) -> Checkpoint:
        return self._with_live_rights(super().checkpoint())


__all__ = [
    "CitationLink",
    "CitationYear",
    "OpenAlexAdapter",
    "OpenAlexMatch",
    "OpenAlexWork",
    "RetrievalRecord",
    "WorkNotFoundError",
    "work_from_api",
]
