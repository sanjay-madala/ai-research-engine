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
from app.ingest.adapter import Adapter, CheckpointStore
from app.ingest.arxiv import ArxivAdapter
from app.ingest.code_data import CodeDataAdapter
from app.ingest.hf_seed import HuggingFaceSeedAdapter
from app.ingest.manual import ManualImportAdapter
from app.ingest.openalex import OpenAlexAdapter
from app.ingest.openreview import OpenReviewAdapter
from app.ingest.rights_matrix import RightsDeclaration, RightsMatrix
from app.shared.rights import RightsRecord


class SourceEntry(BaseModel):
    revision: str
    path: str
    manifest_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    query: str | None = None


class CorpusManifest(BaseModel):
    dataset: str
    revision: str
    sources: dict[str, SourceEntry]


def compute_source_digest(source_root: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(source_root.rglob("*")):
        if path.is_file():
            digest.update(path.relative_to(source_root).as_posix().encode())
            digest.update(b"\0")
            digest.update(path.read_bytes())
            digest.update(b"\0")
    return digest.hexdigest()


class UnknownSourceError(KeyError):
    def __init__(self, source: str, known: tuple[str, ...]) -> None:
        super().__init__(source)
        self.source = source
        self.known = known


class FixtureCorpus:
    ADAPTERS: ClassVar[dict[str, Callable[..., Adapter]]] = {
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

    def verify(self, source: str | None = None) -> None:
        for name in (source,) if source is not None else self.source_names():
            actual = compute_source_digest(self.source_root(name))
            if actual != self.manifest_digest(name):
                raise ValueError(
                    f"corpus digest mismatch for {name}: {actual} != {self.manifest_digest(name)}"
                )

    def rights_matrix(self, source: str) -> RightsMatrix:
        matrix = RightsMatrix()
        path = self.source_root(source) / "rights.json"
        if not path.exists():
            return matrix
        declaration = RightsDeclaration.model_validate_json(path.read_bytes())
        for entry in declaration.records:
            matrix.record(
                source,
                RightsRecord(
                    use=entry.use,
                    decision=entry.decision,
                    basis=entry.basis,
                    checked_at=entry.checked_at,
                    responsible_role=entry.responsible_role,
                ),
            )
        return matrix

    def adapter_for(
        self,
        source: str,
        *,
        checkpoints: CheckpointStore | None = None,
        rights: RightsMatrix | None = None,
    ) -> Adapter:
        factory = self.ADAPTERS.get(source)
        if factory is None:
            raise UnknownSourceError(source, tuple(sorted(self.ADAPTERS)))
        root = self.source_root(source)
        matrix = rights if rights is not None else self.rights_matrix(source)
        if source == "openalex":
            return OpenAlexAdapter(
                root, query=self.entry(source).query or "", checkpoints=checkpoints, rights=matrix
            )
        return factory(root, checkpoints=checkpoints, rights=matrix)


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
