"""IN-06 manual import adapter (spec section 4.1).

Accepts a DOI, URL or supplied PDF plus attribution, source, availability date
and permitted uses. Manual records stay unverified and are isolated from
benchmark snapshots until a curator verifies them.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import UTC, date, datetime, time
from pathlib import Path

from pydantic import BaseModel, Field, model_validator

from app.domain.errors import InvalidScientificInput
from app.domain.types import RightsDecision, RightsUse
from app.ingest.adapter import (
    BaseAdapter,
    CheckpointStore,
    DiscoveryPage,
    NormalizedRecord,
    RawRecord,
    payload_files,
)
from app.ingest.retry import VersionUnavailableError
from app.ingest.rights_matrix import RightsMatrix
from app.shared.rights import RightsRecord, require_right


class ManualImport(BaseModel):
    doi: str | None = None
    url: str | None = None
    pdf_path: str | None = None
    attribution: str = Field(min_length=1)
    source: str = Field(min_length=1)
    availability_date: date
    rights_checked_at: datetime | None = None
    verified: bool = False
    permitted_uses: tuple[RightsUse, ...] = ()
    unpermitted_uses: tuple[RightsUse, ...] = ()

    @model_validator(mode="after")
    def _require_locator(self) -> ManualImport:
        if not any((self.doi, self.url, self.pdf_path)):
            raise InvalidScientificInput(
                "manual_locator_missing",
                "manual import needs a DOI, URL or supplied PDF",
                field="doi",
            )
        return self

    @property
    def identifier(self) -> str:
        return str(self.doi or self.url or self.pdf_path)


def benchmark_snapshot_records(records: Sequence[NormalizedRecord]) -> list[NormalizedRecord]:
    """Unverified records never reach a benchmark snapshot."""
    return [record for record in records if record.verified]


class ManualImportAdapter(BaseAdapter):
    source_id = "IN-06"
    source_name = "manual"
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

    def records(self) -> list[ManualImport]:
        return [
            ManualImport.model_validate_json(path.read_bytes())
            for path in payload_files(self._root)
        ]

    def record(self, identifier: str) -> ManualImport:
        for record in self.records():
            if record.identifier == identifier:
                return record
        raise VersionUnavailableError(f"no manual import {identifier}")

    def rights_for(self, artefact_id: str) -> tuple[RightsRecord, ...]:
        record = self.record(artefact_id)
        checked_at = record.rights_checked_at or datetime.combine(
            record.availability_date, time.min, tzinfo=UTC
        )
        records: list[RightsRecord] = []
        for use in RightsUse:
            if use in record.permitted_uses:
                decision = RightsDecision.ALLOWED
            elif use in record.unpermitted_uses:
                decision = RightsDecision.DENIED
            else:
                decision = RightsDecision.UNKNOWN
            records.append(
                RightsRecord(
                    use=use,
                    decision=decision,
                    basis=f"manual attribution by {record.attribution}",
                    checked_at=checked_at,
                    responsible_role="curator",
                )
            )
        return tuple(records)

    def check_right(self, artefact_id: str, use: RightsUse) -> None:
        require_right(self.rights_for(artefact_id), use)

    async def discover(self, cursor: str | None = None) -> DiscoveryPage:
        records = self.records()
        payload = b"".join(path.read_bytes() for path in payload_files(self._root))
        self._record_fetch(payload, self.payload_digest)
        self._cursor = None
        return DiscoveryPage(
            cursor=cursor,
            next_cursor=None,
            external_ids=tuple(sorted(record.identifier for record in records)),
            upstream_revision=self.upstream_revision,
            retrieved_at=self.retrieved_at,
            payload_digest=self.payload_digest,
        )

    async def fetch_metadata(self, external_id: str) -> RawRecord:
        record = self.record(external_id)
        return RawRecord(
            external_id=record.identifier,
            revision=record.availability_date.isoformat(),
            payload=record.model_dump_json().encode(),
            url=record.url,
        )

    async def fetch_version(self, external_id: str, revision: str) -> RawRecord:
        record = self.record(external_id)
        if record.availability_date.isoformat() != revision:
            raise VersionUnavailableError(
                f"{external_id} has no revision {revision}; "
                f"recorded {record.availability_date.isoformat()}"
            )
        return await self.fetch_metadata(external_id)

    async def normalize(self, raw: RawRecord) -> NormalizedRecord:
        record = ManualImport.model_validate_json(raw.payload)
        return NormalizedRecord(
            source=self.source_name,
            external_id=record.identifier,
            revision=raw.revision,
            public_time=datetime.combine(record.availability_date, time.min, tzinfo=UTC),
            year=record.availability_date.year,
            url=record.url,
            verified=record.verified,
            fields={
                "attribution": record.attribution,
                "source": record.source,
                "availability_date": record.availability_date.isoformat(),
                "permitted_uses": [use.value for use in record.permitted_uses],
                "unpermitted_uses": [use.value for use in record.unpermitted_uses],
                "pdf_path": record.pdf_path,
                "doi": record.doi,
            },
        )


def load_manual_import(path: Path) -> ManualImport:
    return ManualImport.model_validate(json.loads(path.read_bytes()))
