"""Adapter protocol and shared ingest models (spec section 4.1).

Every adapter exposes discover, fetch_metadata, fetch_version, normalize and
checkpoint; list_replies is an optional capability. A checkpoint persists the
cursor, upstream revision, retrieval timestamp, payload digest, rights status
and adapter version.
"""

from __future__ import annotations

import hashlib
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field

from app.domain.types import DecisionCategory, DecisionLabelSource, RightsDecision, utc_now
from app.ingest.rights_matrix import RightsMatrix
from app.shared.rights import RightsRecord


def payload_files(root: Path, pattern: str = "*.json") -> list[Path]:
    """Recorded payload files, excluding the rights declaration."""
    return [
        path
        for path in sorted(root.glob(pattern))
        if path.is_file() and path.name != "rights.json"
    ]


class RawRecord(BaseModel):
    model_config = ConfigDict(frozen=True)

    external_id: str = Field(min_length=1)
    revision: str = Field(min_length=1)
    payload: bytes
    content_type: str = "application/json"
    url: str | None = None
    retrieved_at: datetime = Field(default_factory=utc_now)

    @property
    def payload_digest(self) -> str:
        return hashlib.sha256(self.payload).hexdigest()


class NormalizedRecord(BaseModel):
    model_config = ConfigDict(frozen=True)

    source: str = Field(min_length=1)
    external_id: str = Field(min_length=1)
    revision: str = Field(min_length=1)
    title: str | None = None
    authors: tuple[str, ...] = ()
    public_time: datetime | None = None
    created_time: datetime | None = None
    published_time: datetime | None = None
    modified_time: datetime | None = None
    forum: str | None = None
    parent_id: str | None = None
    invitation: str | None = None
    decision: str | None = None
    decision_note: str | None = None
    normalized_decision: DecisionCategory = DecisionCategory.UNKNOWN
    label_source: DecisionLabelSource = DecisionLabelSource.DATASET_REPORTED
    venue: str | None = None
    year: int | None = None
    url: str | None = None
    verified: bool = True
    fields: dict[str, Any] = Field(default_factory=dict)

    @property
    def identity(self) -> tuple[str, str, str]:
        return (self.source, self.external_id, self.revision)


class DiscoveryPage(BaseModel):
    model_config = ConfigDict(frozen=True)

    cursor: str | None = None
    next_cursor: str | None = None
    external_ids: tuple[str, ...] = ()
    upstream_revision: str
    retrieved_at: datetime
    payload_digest: str = Field(pattern=r"^[0-9a-f]{64}$")


class Checkpoint(BaseModel):
    model_config = ConfigDict(frozen=True)

    adapter: str = Field(min_length=1)
    source_id: str = Field(min_length=1)
    cursor: str | None
    upstream_revision: str = Field(min_length=1)
    retrieved_at: datetime
    payload_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    rights_status: RightsDecision
    adapter_version: str = Field(min_length=1)


class CheckpointStore(Protocol):
    def get(self, adapter: str) -> Checkpoint | None: ...

    def put(self, checkpoint: Checkpoint) -> None: ...


class InMemoryCheckpointStore:
    """Process-local checkpoint store used by tests and the fixture corpus."""

    def __init__(self) -> None:
        self._items: dict[str, Checkpoint] = {}

    def get(self, adapter: str) -> Checkpoint | None:
        return self._items.get(adapter)

    def put(self, checkpoint: Checkpoint) -> None:
        self._items[checkpoint.adapter] = checkpoint


class BaseAdapter:
    """Shared checkpoint bookkeeping for concrete adapters."""

    source_id: str = ""
    source_name: str = ""
    adapter_version: str = "1.0.0"

    def __init__(
        self,
        *,
        checkpoints: CheckpointStore | None = None,
        rights: RightsMatrix | None = None,
    ) -> None:
        self._checkpoints: CheckpointStore = (
            checkpoints if checkpoints is not None else InMemoryCheckpointStore()
        )
        self._rights = rights
        self._cursor: str | None = None
        self._upstream_revision = "unknown"
        self._retrieved_at = utc_now()
        self._payload_digest = hashlib.sha256(b"").hexdigest()

    @property
    def cursor(self) -> str | None:
        return self._cursor

    @property
    def checkpoints(self) -> CheckpointStore:
        return self._checkpoints

    @property
    def upstream_revision(self) -> str:
        return self._upstream_revision

    @property
    def retrieved_at(self) -> datetime:
        return self._retrieved_at

    @property
    def payload_digest(self) -> str:
        return self._payload_digest

    def _record_fetch(
        self, payload: bytes, upstream_revision: str, cursor: str | None = None
    ) -> None:
        self._payload_digest = hashlib.sha256(payload).hexdigest()
        self._upstream_revision = upstream_revision
        self._retrieved_at = utc_now()
        if cursor is not None:
            self._cursor = cursor

    def resume_cursor(self) -> str | None:
        checkpoint = self._checkpoints.get(self.source_name)
        return checkpoint.cursor if checkpoint is not None else None

    def rights_for(self, artefact_id: str) -> tuple[RightsRecord, ...]:
        if self._rights is None:
            return ()
        return self._rights.records(self.source_name)

    def checkpoint(self) -> Checkpoint:
        rights_status = (
            self._rights.status(self.source_name)
            if self._rights is not None
            else RightsDecision.UNKNOWN
        )
        checkpoint = Checkpoint(
            adapter=self.source_name,
            source_id=self.source_id,
            cursor=self._cursor,
            upstream_revision=self._upstream_revision,
            retrieved_at=self._retrieved_at,
            payload_digest=self._payload_digest,
            rights_status=rights_status,
            adapter_version=self.adapter_version,
        )
        self._checkpoints.put(checkpoint)
        return checkpoint


@runtime_checkable
class Adapter(Protocol):
    source_id: str
    source_name: str
    adapter_version: str

    @property
    def retrieved_at(self) -> datetime: ...

    async def discover(self, cursor: str | None = None) -> DiscoveryPage: ...

    async def fetch_metadata(self, external_id: str) -> RawRecord: ...

    async def fetch_version(self, external_id: str, revision: str) -> RawRecord: ...

    async def normalize(self, raw: RawRecord) -> NormalizedRecord: ...

    def checkpoint(self) -> Checkpoint: ...


@runtime_checkable
class ReplyLister(Protocol):
    async def list_replies(self, forum_id: str) -> list[RawRecord]: ...


@runtime_checkable
class VersionLister(Protocol):
    def available_versions(self, external_id: str) -> list[str]: ...


@runtime_checkable
class RightsProvider(Protocol):
    def rights_for(self, artefact_id: str) -> tuple[RightsRecord, ...]: ...
