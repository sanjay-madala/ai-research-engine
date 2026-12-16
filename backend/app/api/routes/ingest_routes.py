"""POST /imports and import status (spec sections 4.1, 4.3, 15 and 18.1).

Every mutation takes an ``Idempotency-Key``. A replay returns the stored
response with no duplicate side effects; a duplicate import (same source and
revision under a new key) creates no duplicate versions.

Rights are enforced per artefact and per use: metadata indexing and local
storage must be allowed before a record is stored. Unknown or denied blocks the
affected artefact while permitted work continues. Fetch failures are retried
(transient) or reconciled (non-retryable), and each discovery page commits a
checkpoint that later imports resume from.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from functools import partial
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app.api.deps import get_actor, get_idempotency_key, get_role, get_store, require_role
from app.domain.errors import (
    BudgetConflict,
    Conflict,
    DomainError,
    Forbidden,
    InvalidScientificInput,
    RightsDenied,
    Throttled,
)
from app.domain.states import check_transition
from app.domain.types import (
    AuditEvent,
    ErrorEnvelope,
    LedgerEntry,
    Provenance,
    RightsUse,
    Role,
    SourceVersionState,
    Submission,
    TransitionRecord,
    Version,
    Work,
    utc_now,
)
from app.ingest.adapter import (
    Adapter,
    InMemoryCheckpointStore,
    RawRecord,
    ReplyLister,
    RightsProvider,
    VersionLister,
)
from app.ingest.corpus import FixtureCorpus, UnknownSourceError
from app.ingest.coverage import IntakeRecord, build_coverage_report
from app.ingest.retry import (
    PermissionDeniedError,
    Sleep,
    SourceError,
    TransientSourceError,
    retry_async,
)
from app.ingest.rights_matrix import aggregate_status, canonical_rights_json, rights_record_id
from app.shared.idempotency import IdempotencyRecord, canonical_request_digest
from app.shared.rights import RightsRecord, require_right
from app.store.base import Store

router = APIRouter(tags=["imports"])

IMPORT_ROLES = frozenset({Role.CURATOR, Role.RESEARCH_ENGINEER})
JOB_READ_ROLES = frozenset({Role.OPERATOR, Role.RESEARCH_DIRECTOR})
REQUIRED_IMPORT_USES = (RightsUse.METADATA_INDEXING, RightsUse.LOCAL_STORAGE)
IMPORT_RATE_VERSION = "import-2026-v1"
IMPORT_RATES_USD: dict[str, float] = {IMPORT_RATE_VERSION: 2.5}


class ImportRequest(BaseModel):
    source: str = Field(min_length=1)
    revision: str = Field(min_length=1)
    manifest_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    policy: str = Field(min_length=1)


class ReconciliationReport(BaseModel):
    source: str
    revision: str
    policy: str
    intake: int = 0
    works_created: int = 0
    versions_created: int = 0
    versions_skipped: int = 0
    versions_quarantined: int = 0
    metadata_persisted: int = 0
    submissions_without_year: int = 0
    excluded: dict[str, int] = Field(default_factory=dict)
    dispositions: dict[str, int] = Field(default_factory=dict)
    rights: dict[str, int] = Field(default_factory=dict)


class ImportAccepted(BaseModel):
    job_id: uuid.UUID
    status: str = "accepted"
    status_url: str
    reserved_usd: float
    reconciliation: ReconciliationReport


class ImportJobRegistry:
    """In-process job view for the slice; durable jobs are a later store slice."""

    def __init__(self) -> None:
        self._jobs: dict[tuple[uuid.UUID, uuid.UUID], tuple[str, ImportAccepted]] = {}

    def put(self, project_id: uuid.UUID, actor: str, job: ImportAccepted) -> None:
        self._jobs.setdefault((project_id, job.job_id), (actor, job))

    def get(self, project_id: uuid.UUID, job_id: uuid.UUID) -> ImportAccepted | None:
        entry = self._jobs.get((project_id, job_id))
        return entry[1] if entry is not None else None

    def submitter(self, project_id: uuid.UUID, job_id: uuid.UUID) -> str | None:
        entry = self._jobs.get((project_id, job_id))
        return entry[0] if entry is not None else None


def get_corpus(request: Request) -> FixtureCorpus:
    corpus: FixtureCorpus | None = getattr(request.app.state, "corpus", None)
    if corpus is None:
        raise Conflict("corpus_unavailable", "no corpus is registered for this deployment")
    return corpus


def get_import_jobs(request: Request) -> ImportJobRegistry:
    registry: ImportJobRegistry | None = getattr(request.app.state, "import_jobs", None)
    if registry is None:
        registry = ImportJobRegistry()
        request.app.state.import_jobs = registry
    return registry


def get_sleep(request: Request) -> Sleep:
    sleep: Sleep | None = getattr(request.app.state, "sleep", None)
    return sleep if sleep is not None else asyncio.sleep


def get_checkpoints(request: Request) -> dict[str, InMemoryCheckpointStore]:
    registry: dict[str, InMemoryCheckpointStore] | None = getattr(
        request.app.state, "checkpoints", None
    )
    if registry is None:
        registry = {}
        request.app.state.checkpoints = registry
    return registry


def _count(counts: dict[str, int], key: str) -> None:
    counts[key] = counts.get(key, 0) + 1


def _request_digest(project_id: uuid.UUID, body: ImportRequest) -> str:
    return canonical_request_digest({"project_id": str(project_id), **body.model_dump()})


def _rights_json(records: tuple[RightsRecord, ...]) -> list[dict[str, str]]:
    return [
        {
            "use": record.use.value,
            "decision": record.decision.value,
            "basis": record.basis,
            "checked_at": record.checked_at.isoformat(),
            "responsible_role": record.responsible_role,
        }
        for record in records
    ]


def _as_domain_error(exc: SourceError) -> DomainError:
    if isinstance(exc, PermissionDeniedError):
        return Forbidden("source_permission_denied", exc.message)
    if isinstance(exc, TransientSourceError):
        return Throttled("source_throttled", f"source kept failing after retries: {exc.message}")
    return Conflict("source_unavailable", exc.message)


async def _reserve_once(store: Store, reservation: LedgerEntry) -> None:
    """Reserve under a deterministic id; a retried attempt is a no-op."""
    try:
        await store.ledger.reserve(reservation)
    except BudgetConflict:
        raise
    except Conflict:
        # The same deterministic reservation was already committed by an
        # earlier attempt of this request. It is reused, never doubled.
        pass


async def _settle_once(store: Store, reservation_id: uuid.UUID, actual_cost: float) -> None:
    try:
        await store.ledger.settle(reservation_id, actual_cost)
    except Conflict:
        # A serialization retry settled this deterministic reservation already.
        pass


async def _existing_version_keys(
    store: Store, project_id: uuid.UUID
) -> set[tuple[str, str, str]]:
    keys: set[tuple[str, str, str]] = set()
    cursor: str | None = None
    while True:
        rows, cursor = await store.versions.list(project_id, cursor=cursor, limit=200)
        for version in rows:
            keys.add((version.source, version.external_id, version.source_revision))
        if cursor is None:
            return keys


async def _existing_works(store: Store, project_id: uuid.UUID) -> dict[str, Work]:
    works: dict[str, Work] = {}
    cursor: str | None = None
    while True:
        rows, cursor = await store.works.list(project_id, cursor=cursor, limit=200)
        for work in rows:
            works[work.canonical_id] = work
        if cursor is None:
            return works


async def _run_import(
    adapter: Adapter,
    store: Store,
    project_id: uuid.UUID,
    actor: str,
    request: ImportRequest,
    *,
    correlation_id: uuid.UUID,
    sleep: Sleep,
) -> ReconciliationReport:
    report = ReconciliationReport(
        source=request.source, revision=request.revision, policy=request.policy
    )
    existing_versions = await _existing_version_keys(store, project_id)
    works = await _existing_works(store, project_id)
    intake: list[IntakeRecord] = []

    def current_provenance() -> Provenance:
        return Provenance(
            source=f"import:{request.source}",
            source_version=request.revision,
            retrieved_at=adapter.retrieved_at,
            extractor=f"{adapter.source_id}@{adapter.adapter_version}",
        )

    async def process(raw: RawRecord) -> None:
        provenance = current_provenance()
        try:
            normalized = await adapter.normalize(raw)
        except SourceError as exc:
            _count(report.excluded, exc.code)
            return
        year = normalized.year
        if year is None and normalized.public_time is not None:
            year = normalized.public_time.year

        rights_records = (
            adapter.rights_for(raw.external_id) if isinstance(adapter, RightsProvider) else ()
        )
        rights_status = aggregate_status(rights_records, REQUIRED_IMPORT_USES)
        _count(report.rights, rights_status.value)
        blocked: list[str] = []
        for use in REQUIRED_IMPORT_USES:
            try:
                require_right(rights_records, use)
            except RightsDenied:
                blocked.append(use.value)
        exclusion_reason = f"rights_denied:{','.join(blocked)}" if blocked else None

        intake.append(
            IntakeRecord(
                record_id=f"{normalized.source}:{normalized.external_id}:{normalized.revision}",
                year=year,
                domain=str(normalized.fields.get("domain", "unknown")),
                decision=normalized.normalized_decision,
                label_source=normalized.label_source,
                venue_verified=normalized.label_source.value == "venue_verified",
                has_code=bool(normalized.fields.get("code_available", False)),
                exclusion_reason=exclusion_reason,
            )
        )
        if exclusion_reason is not None:
            _count(report.excluded, exclusion_reason)
            return

        identity = normalized.identity
        if identity in existing_versions:
            report.versions_skipped += 1
            return

        canonical_id = f"{normalized.source}:{normalized.forum or normalized.external_id}"
        work = works.get(canonical_id)
        if work is None:
            attribution = normalized.fields.get("attribution")
            aliases = tuple(
                dict.fromkeys(
                    value
                    for value in (normalized.url, normalized.fields.get("doi"))
                    if isinstance(value, str) and value
                )
            )
            topic = normalized.fields.get("domain")
            work = await store.works.create(
                Work(
                    project_id=project_id,
                    actor=actor,
                    provenance=provenance,
                    canonical_id=canonical_id,
                    topic=str(topic) if topic else None,
                    public_attribution=(
                        str(attribution)
                        if attribution
                        else (", ".join(normalized.authors) or None)
                    ),
                    aliases=aliases,
                )
            )
            works[canonical_id] = work
            report.works_created += 1

        target_state = (
            SourceVersionState.VERIFIED
            if normalized.verified
            else SourceVersionState.QUARANTINED
        )
        rights_ref = await store.artifacts.put(
            canonical_rights_json(rights_records).encode(), "application/json"
        )
        rights_id = rights_record_id(rights_records)
        version = Version(
            project_id=project_id,
            actor=actor,
            provenance=provenance,
            work_id=work.id,
            source=normalized.source,
            external_id=normalized.external_id,
            source_revision=normalized.revision,
            public_time=normalized.public_time,
            digest=raw.payload_digest,
            rights_id=rights_id,
            state=SourceVersionState.REGISTERED,
        )
        raw_ref = await store.artifacts.put(raw.payload, raw.content_type)
        metadata_ref = await store.artifacts.put(
            json.dumps(
                {
                    "normalized": normalized.model_dump(mode="json"),
                    "rights": _rights_json(rights_records),
                    "adapter": {
                        "source_id": adapter.source_id,
                        "version": adapter.adapter_version,
                    },
                },
                sort_keys=True,
            ).encode(),
            "application/json",
        )
        await store.versions.create(version)
        await store.audit.append(
            AuditEvent(
                project_id=project_id,
                actor=actor,
                provenance=provenance,
                entity_type="version",
                entity_id=version.id,
                prior_revision=0,
                operation="corpus.imported",
                reason=json.dumps(
                    {
                        "raw_digest": raw_ref.digest,
                        "metadata_digest": metadata_ref.digest,
                        "rights_digest": rights_ref.digest,
                        "rights_id": str(rights_id),
                        "rights_status": rights_status.value,
                    },
                    sort_keys=True,
                ),
                correlation_id=correlation_id,
            )
        )
        transition = TransitionRecord(
            actor=actor,
            timestamp=utc_now(),
            previous_revision=version.revision,
            new_revision=version.revision + 1,
            reason=(
                f"import {normalized.source} {normalized.external_id}@{normalized.revision}: "
                f"{SourceVersionState.REGISTERED.value} -> {target_state.value}"
            ),
        )
        check_transition(
            "source_version",
            SourceVersionState.REGISTERED.value,
            target_state.value,
            transition,
        )
        version = await store.versions.update(
            version.model_copy(
                update={
                    "state": target_state,
                    "revision": transition.new_revision,
                    "updated_at": transition.timestamp,
                }
            ),
            expected_revision=transition.previous_revision,
        )
        await store.audit.append(
            AuditEvent(
                project_id=project_id,
                actor=actor,
                provenance=provenance,
                entity_type="version",
                entity_id=version.id,
                prior_revision=transition.previous_revision,
                operation="version.state_changed",
                reason=transition.model_dump_json(),
                correlation_id=correlation_id,
            )
        )
        existing_versions.add(identity)
        report.versions_created += 1
        report.metadata_persisted += 1
        if target_state is SourceVersionState.QUARANTINED:
            report.versions_quarantined += 1
        if year is None:
            report.submissions_without_year += 1
            return
        await store.submissions.create(
            Submission(
                project_id=project_id,
                actor=actor,
                provenance=provenance,
                version_id=version.id,
                venue=normalized.venue or request.source,
                year=year,
                forum=normalized.forum,
                original_decision=normalized.decision or "",
                normalized_decision=normalized.normalized_decision,
                label_source=normalized.label_source,
                decision_note=normalized.decision_note,
                decision_available=normalized.decision is not None,
            )
        )

    async def ingest_external_id(external_id: str) -> None:
        if isinstance(adapter, VersionLister):
            try:
                versions = adapter.available_versions(external_id)
            except SourceError as exc:
                _count(report.excluded, exc.code)
                versions = []
            for revision in versions:
                try:
                    raw = await retry_async(
                        partial(adapter.fetch_version, external_id, revision), sleep=sleep
                    )
                except SourceError as exc:
                    _count(report.excluded, exc.code)
                    continue
                await process(raw)
        else:
            try:
                raw = await retry_async(
                    partial(adapter.fetch_metadata, external_id), sleep=sleep
                )
            except SourceError as exc:
                _count(report.excluded, exc.code)
                return
            await process(raw)
        if isinstance(adapter, ReplyLister):
            try:
                replies = await retry_async(
                    partial(adapter.list_replies, external_id), sleep=sleep
                )
            except SourceError as exc:
                _count(report.excluded, exc.code)
            else:
                for raw in replies:
                    await process(raw)

    cursor: str | None = None
    while True:
        page = await retry_async(partial(adapter.discover, cursor), sleep=sleep)
        for external_id in page.external_ids:
            await ingest_external_id(external_id)
        if page.next_cursor is None:
            break
        cursor = page.next_cursor

    report.intake = len(intake)
    report.dispositions = build_coverage_report(intake).dispositions
    return report


@router.post(
    "/projects/{project_id}/imports", status_code=202, response_model=ImportAccepted
)
async def create_import(
    project_id: uuid.UUID,
    body: ImportRequest,
    request: Request,
    actor: Annotated[str, Depends(get_actor)],
    role: Annotated[Role, Depends(get_role)],
    idempotency_key: Annotated[str, Depends(get_idempotency_key)],
) -> ImportAccepted:
    require_role(role, IMPORT_ROLES)
    store = get_store(request)
    corpus = get_corpus(request)
    rate_usd = IMPORT_RATES_USD[IMPORT_RATE_VERSION]
    # Deterministic ids: a serialization retry or a replayed request can never
    # reserve twice or mint a second job for the same (project, key).
    reservation_id = uuid.uuid5(
        uuid.NAMESPACE_URL, f"import-reservation:{project_id}:{idempotency_key}"
    )
    job_id = uuid.uuid5(uuid.NAMESPACE_URL, f"import-job:{project_id}:{idempotency_key}")
    reservation = LedgerEntry(
        project_id=project_id,
        actor=actor,
        provenance=Provenance(source="imports", source_version=body.revision),
        reservation_id=reservation_id,
        currency="USD",
        resource="import",
        quantity=1.0,
        # The memory ledger reads the amount from the rate-version suffix; a
        # real ledger resolves IMPORT_RATE_VERSION against its rate table.
        rate_version=f"{IMPORT_RATE_VERSION}={rate_usd}",
        event_key=f"import:{project_id}:{idempotency_key}",
    )
    committed_adapters: list[Adapter] = []

    async def action() -> dict[str, object]:
        try:
            entry = corpus.entry(body.source)
        except UnknownSourceError as exc:
            raise InvalidScientificInput(
                "unknown_source", f"unknown source '{body.source}'", field="source"
            ) from exc
        if body.manifest_digest != entry.manifest_digest:
            raise InvalidScientificInput(
                "manifest_mismatch",
                "manifest_digest does not match the pinned corpus manifest",
                field="manifest_digest",
            )
        if body.revision != entry.revision:
            raise Conflict(
                "revision_conflict",
                f"source is pinned at revision {entry.revision}, not {body.revision}",
                field="revision",
            )
        try:
            corpus.verify(body.source)
        except ValueError as exc:
            raise InvalidScientificInput(
                "manifest_mismatch", str(exc), field="manifest_digest"
            ) from exc

        checkpoints = get_checkpoints(request).setdefault(
            body.source, InMemoryCheckpointStore()
        )
        adapter = corpus.adapter_for(body.source, checkpoints=checkpoints)
        committed_adapters.append(adapter)
        sleep = get_sleep(request)
        await _reserve_once(store, reservation)
        try:
            reconciliation = await _run_import(
                adapter,
                store,
                project_id,
                actor,
                body,
                correlation_id=job_id,
                sleep=sleep,
            )
        except SourceError as exc:
            raise _as_domain_error(exc) from exc
        # The reservation stays active if the import fails: a same-key retry
        # reuses the deterministic id and settles it exactly once.
        await _settle_once(store, reservation.reservation_id, rate_usd)

        accepted = ImportAccepted(
            job_id=job_id,
            status_url=f"/v1/projects/{project_id}/imports/{job_id}",
            reserved_usd=rate_usd,
            reconciliation=reconciliation,
        )
        get_import_jobs(request).put(project_id, actor, accepted)
        return accepted.model_dump(mode="json")

    stored = await store.idempotency.run_once(
        IdempotencyRecord(
            project_id=project_id,
            key=idempotency_key,
            request_digest=_request_digest(project_id, body),
            response={},
        ),
        action,
    )
    # The cursor is committed only after the idempotency response is durable:
    # a rolled-back import never leaves a cursor pointing past missing records.
    if committed_adapters:
        committed_adapters[-1].checkpoint()
    return ImportAccepted.model_validate(stored)


@router.get("/projects/{project_id}/imports/{job_id}", response_model=None)
async def get_import(
    project_id: uuid.UUID,
    job_id: uuid.UUID,
    request: Request,
    actor: Annotated[str, Depends(get_actor)],
    role: Annotated[Role, Depends(get_role)],
) -> ImportAccepted | JSONResponse:
    registry = get_import_jobs(request)
    job = registry.get(project_id, job_id)
    if job is None:
        envelope = ErrorEnvelope(code="not_found", message=f"import job {job_id} not found")
        return JSONResponse(status_code=404, content=envelope.model_dump())
    if actor != registry.submitter(project_id, job_id) and role not in JOB_READ_ROLES:
        raise Forbidden(
            "role_denied",
            "only the submitting actor or an operator/director may read this job",
        )
    return job


__all__ = [
    "IMPORT_RATES_USD",
    "IMPORT_RATE_VERSION",
    "IMPORT_ROLES",
    "JOB_READ_ROLES",
    "REQUIRED_IMPORT_USES",
    "ImportAccepted",
    "ImportJobRegistry",
    "ImportRequest",
    "ReconciliationReport",
    "router",
]
