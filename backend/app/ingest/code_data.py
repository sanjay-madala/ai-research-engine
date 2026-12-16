"""IN-05 code and data adapter (spec section 4.1).

Records the upstream URL, claimed association, commit, release date, licence,
dependency lock and model/dataset versions. A repository match alone is never
enough: the adapter requires evidence that the code implements the selected
variant.
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

from pydantic import BaseModel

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


class DependencyLock(BaseModel):
    file: str
    sha256: str


class ImplementationEvidence(BaseModel):
    variant: str
    config_file: str
    matches_reported_table: str | None = None


class CodeDataRecord(BaseModel):
    upstream_url: str
    claimed_association: str
    commit: str | None = None
    release_date: date | None = None
    license: str | None = None
    dependency_lock: DependencyLock | None = None
    model_versions: dict[str, str] = {}
    dataset_versions: dict[str, str] = {}
    implementation_evidence: ImplementationEvidence | None = None


class AssociationVerdict(BaseModel):
    verified: bool
    reason: str
    missing: tuple[str, ...] = ()


class CodeDataAdapter(BaseAdapter):
    source_id = "IN-05"
    source_name = "code_data"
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

    def records(self) -> list[CodeDataRecord]:
        return [
            CodeDataRecord.model_validate_json(path.read_bytes())
            for path in payload_files(self._root)
        ]

    def record(self, upstream_url: str) -> CodeDataRecord:
        for record in self.records():
            if record.upstream_url == upstream_url:
                return record
        raise VersionUnavailableError(f"no recorded repository {upstream_url}")

    def verify_association(self, record: CodeDataRecord) -> AssociationVerdict:
        missing: list[str] = []
        if record.commit is None:
            missing.append("commit")
        if record.release_date is None:
            missing.append("release_date")
        if record.license is None:
            missing.append("license")
        if record.dependency_lock is None:
            missing.append("dependency_lock")
        if record.implementation_evidence is None:
            missing.append("implementation_evidence")
        if not missing:
            return AssociationVerdict(verified=True, reason="variant_evidence_present")
        if record.implementation_evidence is None and record.commit is not None:
            return AssociationVerdict(
                verified=False,
                reason="no_implementation_evidence",
                missing=("implementation_evidence",),
            )
        if record.commit is None:
            return AssociationVerdict(
                verified=False, reason="repository_match_only", missing=tuple(missing)
            )
        return AssociationVerdict(verified=False, reason="incomplete_record", missing=tuple(missing))

    async def discover(self, cursor: str | None = None) -> DiscoveryPage:
        records = self.records()
        payload = b"".join(path.read_bytes() for path in payload_files(self._root))
        self._record_fetch(payload, self.payload_digest)
        self._cursor = None
        return DiscoveryPage(
            cursor=cursor,
            next_cursor=None,
            external_ids=tuple(sorted(record.upstream_url for record in records)),
            upstream_revision=self.upstream_revision,
            retrieved_at=self.retrieved_at,
            payload_digest=self.payload_digest,
        )

    async def fetch_metadata(self, external_id: str) -> RawRecord:
        record = self.record(external_id)
        return RawRecord(
            external_id=record.upstream_url,
            revision=record.commit or "unverified",
            payload=record.model_dump_json().encode(),
            url=record.upstream_url,
        )

    async def fetch_version(self, external_id: str, revision: str) -> RawRecord:
        record = self.record(external_id)
        if record.commit != revision:
            raise VersionUnavailableError(
                f"{external_id} has no recorded commit {revision}; found {record.commit}"
            )
        return await self.fetch_metadata(external_id)

    async def normalize(self, raw: RawRecord) -> NormalizedRecord:
        record = CodeDataRecord.model_validate_json(raw.payload)
        verdict = self.verify_association(record)
        return NormalizedRecord(
            source=self.source_name,
            external_id=record.upstream_url,
            revision=raw.revision,
            title=record.claimed_association,
            url=record.upstream_url,
            year=record.release_date.year if record.release_date else None,
            verified=verdict.verified,
            fields={
                "claimed_association": record.claimed_association,
                "code_available": verdict.verified,
                "commit": record.commit,
                "release_date": record.release_date.isoformat() if record.release_date else None,
                "license": record.license,
                "dependency_lock": (
                    record.dependency_lock.model_dump() if record.dependency_lock else None
                ),
                "model_versions": record.model_versions,
                "dataset_versions": record.dataset_versions,
                "association_verdict": verdict.model_dump(),
            },
        )


def load_code_data_record(path: Path) -> CodeDataRecord:
    return CodeDataRecord.model_validate(json.loads(path.read_bytes()))
