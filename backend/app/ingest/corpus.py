"""Fixture corpus registry (spec sections 4.1 and 18.1).

Wires the six source adapters to their recorded payload directories and pins
each source's revision and manifest digest. Live fetching stays behind a flag
and is out of this slice.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from pathlib import Path
from typing import ClassVar, Literal

from pydantic import BaseModel, Field

from app.domain.types import DecisionCategory, DecisionLabelSource
from app.ingest.adapter import Adapter
from app.ingest.arxiv import ArxivAdapter
from app.ingest.code_data import CodeDataAdapter
from app.ingest.hf_seed import HuggingFaceSeedAdapter
from app.ingest.manual import ManualImportAdapter
from app.ingest.openalex import OpenAlexAdapter
from app.ingest.openreview import OpenReviewAdapter


class SourceEntry(BaseModel):
    revision: str
    path: str
    manifest_digest: str = Field(pattern=r"^[0-9a-f]{64}$")


class CorpusManifest(BaseModel):
    dataset: str
    revision: str
    sources: dict[str, SourceEntry]


def compute_source_digest(source_root: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(source_root.rglob("*")):
        if path.is_file():
            digest.update(path.read_bytes())
    return digest.hexdigest()


class UnknownSourceError(KeyError):
    def __init__(self, source: str, known: tuple[str, ...]) -> None:
        super().__init__(source)
        self.source = source
        self.known = known


class FixtureCorpus:
    ADAPTERS: ClassVar[dict[str, Callable[[Path], Adapter]]] = {
        "hf_seed": HuggingFaceSeedAdapter,
        "openreview": OpenReviewAdapter,
        "arxiv": ArxivAdapter,
        "openalex": OpenAlexAdapter,
        "code_data": CodeDataAdapter,
        "manual": ManualImportAdapter,
    }

    def __init__(self, root: Path) -> None:
        self._root = root

    def manifest(self) -> CorpusManifest:
        return CorpusManifest.model_validate_json((self._root / "manifest.json").read_bytes())

    def source_names(self) -> tuple[str, ...]:
        return tuple(sorted(self.manifest().sources))

    def entry(self, source: str) -> SourceEntry:
        sources = self.manifest().sources
        if source not in sources:
            raise UnknownSourceError(source, tuple(sorted(sources)))
        return sources[source]

    def manifest_digest(self, source: str) -> str:
        return self.entry(source).manifest_digest

    def source_root(self, source: str) -> Path:
        return self._root / self.entry(source).path

    def verify(self) -> None:
        for source in self.source_names():
            actual = compute_source_digest(self.source_root(source))
            if actual != self.manifest_digest(source):
                raise ValueError(
                    f"corpus digest mismatch for {source}: {actual} != {self.manifest_digest(source)}"
                )

    def adapter_for(self, source: str) -> Adapter:
        adapter_type = self.ADAPTERS.get(source)
        if adapter_type is None:
            raise UnknownSourceError(source, tuple(sorted(self.ADAPTERS)))
        return adapter_type(self.source_root(source))


class FixtureReview(BaseModel):
    reviewer: str = Field(min_length=1)
    rating: int = Field(ge=1, le=10)
    stance: Literal["positive", "negative", "mixed"]
    claim: str = Field(min_length=1)
    text: str = Field(min_length=1)


class FixtureRecord(BaseModel):
    record_id: str = Field(min_length=1)
    forum_id: str = Field(min_length=1)
    family_id: str = Field(min_length=1)
    year: int = Field(ge=2018)
    domain: str = Field(min_length=1)
    decision: DecisionCategory
    label_source: DecisionLabelSource
    has_code: bool
    versions: tuple[str, ...] = Field(min_length=1)
    reviews: tuple[FixtureReview, ...] = ()
    replies: tuple[str, ...] = ()
    table_status: Literal["ok", "unreadable", "missing"] = "ok"
    numbers_status: Literal["ok", "conflicting", "missing"] = "ok"


class StratifiedFixture(BaseModel):
    schema_version: str
    seed: int
    streams: dict[str, int]
    record_count: int = Field(ge=0)
    records: tuple[FixtureRecord, ...] = ()


def load_stratified_fixture(path: Path) -> StratifiedFixture:
    fixture = StratifiedFixture.model_validate_json(path.read_bytes())
    if fixture.record_count != len(fixture.records):
        raise ValueError(
            f"fixture manifest says {fixture.record_count} records, found {len(fixture.records)}"
        )
    return fixture
