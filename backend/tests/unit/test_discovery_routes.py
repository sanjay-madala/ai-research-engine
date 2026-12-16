from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime

import pytest
from httpx import ASGITransport, AsyncClient

from app.api.routes import discovery_routes
from app.discovery.protocols import REQUIRED_PROTOCOL_FIELDS, protocol_content_digest
from app.domain.types import (
    Candidate,
    CandidateStatus,
    Mode,
    Protocol,
    Provenance,
    Snapshot,
    StrategyName,
)
from app.main import create_app
from tests.support.memory_store import InMemoryIdempotency, InMemoryStore


@pytest.fixture
async def client(memory_store: InMemoryStore) -> AsyncClient:
    app = create_app()
    app.state.store = memory_store
    app.include_router(discovery_routes.router, prefix="/v1")
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as http_client:
        yield http_client


def _headers(role: str = "research_director", key: str = "key-1") -> dict[str, str]:
    return {"X-Actor": "actor-1", "X-Role": role, "Idempotency-Key": key}


def _snapshot(project_id: uuid.UUID, mode: Mode = Mode.HISTORICAL_REPLAY) -> Snapshot:
    return Snapshot(
        project_id=project_id,
        actor="fixture",
        provenance=Provenance(source="fixture"),
        mode=mode,
        permitted_record_ids=(),
        record_hashes={},
        cutoff=datetime(2022, 12, 31, tzinfo=UTC),
        policy_version="v1",
        index_version="v1",
        manifest_digest="d" * 64,
    )


def _run_payload(snapshot_id: uuid.UUID, **overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "snapshot_id": str(snapshot_id),
        "mode": "historical_replay",
        "arm": "E",
        "strategies": ["complementary_weaknesses", "changed_feasibility"],
        "model_policy": "approved-replay-v1",
        "limit": 10,
        "max_cost_usd": 40,
        "allow_live_search": False,
        "seed": 7391,
    }
    payload.update(overrides)
    return payload


async def _seed_snapshot(store: InMemoryStore, project_id: uuid.UUID, mode: Mode = Mode.HISTORICAL_REPLAY) -> Snapshot:
    snapshot = _snapshot(project_id, mode)
    await store.snapshots.create(snapshot)
    return snapshot


def _candidate(
    project_id: uuid.UUID,
    snapshot_id: uuid.UUID,
    status: CandidateStatus = CandidateStatus.SCREENED,
    score: float | None = None,
    strategy: StrategyName = StrategyName.CHANGED_FEASIBILITY,
) -> Candidate:
    return Candidate(
        project_id=project_id,
        actor="fixture",
        provenance=Provenance(source="fixture"),
        snapshot_id=snapshot_id,
        strategy=strategy,
        source_claim_ids=(uuid.uuid4(),),
        objection_ids=(),
        proposed_change="reprice the workload",
        counterargument="the cost drop may not preserve quality",
        prediction="cost falls with equal accuracy",
        failure_condition="accuracy drops",
        primary_metric="accuracy",
        score=score,
        status=status,
    )


def _protocol_fields() -> dict[str, object]:
    fields: dict[str, object] = {}
    for group_fields in REQUIRED_PROTOCOL_FIELDS.values():
        for name in group_fields:
            fields[name] = f"{name}-value"
    fields.update(
        {
            "claim_ids": [str(uuid.uuid4())],
            "ablations": ["drop the identity field"],
            "seeds": [11, 23],
            "dollars": 120.0,
            "smallest_useful_effect": 0.05,
            "retry_ceiling": 2,
            "numerical_tolerance": 0.01,
            "decision_date": "2026-12-31",
        }
    )
    return fields


async def test_discovery_run_accepted_and_reserves_budget(
    client: AsyncClient, memory_store: InMemoryStore, project_id: uuid.UUID
) -> None:
    snapshot = await _seed_snapshot(memory_store, project_id)
    response = await client.post(
        f"/v1/projects/{project_id}/discovery-runs",
        json=_run_payload(snapshot.id),
        headers=_headers(),
    )
    assert response.status_code == 202
    body = response.json()
    assert body["status"] == "queued"
    assert body["job_id"]
    assert body["status_url"].endswith(body["job_id"])
    assert body["token_forecast"] == 19000
    assert body["reserved_usd"] == 0.076
    assert len(memory_store.ledger.reservations) == 1
    logs, _ = await memory_store.search_logs.list(project_id)
    assert len(logs) == 1


async def test_live_search_against_replay_is_rejected(
    client: AsyncClient, memory_store: InMemoryStore, project_id: uuid.UUID
) -> None:
    snapshot = await _seed_snapshot(memory_store, project_id)
    response = await client.post(
        f"/v1/projects/{project_id}/discovery-runs",
        json=_run_payload(snapshot.id, allow_live_search=True),
        headers=_headers(),
    )
    assert response.status_code == 422
    assert response.json()["code"] == "live_search_in_replay"
    assert response.json()["field"] == "allow_live_search"
    assert memory_store.ledger.reservations == {}


async def test_mode_mismatch_is_rejected(
    client: AsyncClient, memory_store: InMemoryStore, project_id: uuid.UUID
) -> None:
    snapshot = await _seed_snapshot(memory_store, project_id)
    response = await client.post(
        f"/v1/projects/{project_id}/discovery-runs",
        json=_run_payload(snapshot.id, mode="live_discovery"),
        headers=_headers(),
    )
    assert response.status_code == 422
    assert response.json()["code"] == "mode_snapshot_mismatch"


async def test_unknown_snapshot_is_404(
    client: AsyncClient, project_id: uuid.UUID
) -> None:
    response = await client.post(
        f"/v1/projects/{project_id}/discovery-runs",
        json=_run_payload(uuid.uuid4()),
        headers=_headers(),
    )
    assert response.status_code == 404
    assert response.json()["code"] == "not_found"


async def test_cap_below_forecast_is_409(
    client: AsyncClient, memory_store: InMemoryStore, project_id: uuid.UUID
) -> None:
    snapshot = await _seed_snapshot(memory_store, project_id)
    response = await client.post(
        f"/v1/projects/{project_id}/discovery-runs",
        json=_run_payload(snapshot.id, max_cost_usd=0.01),
        headers=_headers(),
    )
    assert response.status_code == 409
    assert response.json()["code"] == "budget_conflict"
    assert memory_store.ledger.reservations == {}


async def test_invalid_strategy_is_422_envelope(
    client: AsyncClient, memory_store: InMemoryStore, project_id: uuid.UUID
) -> None:
    snapshot = await _seed_snapshot(memory_store, project_id)
    response = await client.post(
        f"/v1/projects/{project_id}/discovery-runs",
        json=_run_payload(snapshot.id, strategies=["bogus"]),
        headers=_headers(),
    )
    assert response.status_code == 422
    assert response.json()["code"] == "invalid_request"
    assert response.json()["field"].startswith("strategies")


async def test_discovery_run_requires_a_permitted_role(
    client: AsyncClient, memory_store: InMemoryStore, project_id: uuid.UUID
) -> None:
    snapshot = await _seed_snapshot(memory_store, project_id)
    response = await client.post(
        f"/v1/projects/{project_id}/discovery-runs",
        json=_run_payload(snapshot.id),
        headers=_headers(role="curator"),
    )
    assert response.status_code == 403
    assert response.json()["code"] == "role_denied"


async def test_discovery_run_replay_is_idempotent(
    client: AsyncClient, memory_store: InMemoryStore, project_id: uuid.UUID
) -> None:
    snapshot = await _seed_snapshot(memory_store, project_id)
    first = await client.post(
        f"/v1/projects/{project_id}/discovery-runs",
        json=_run_payload(snapshot.id),
        headers=_headers(),
    )
    second = await client.post(
        f"/v1/projects/{project_id}/discovery-runs",
        json=_run_payload(snapshot.id),
        headers=_headers(),
    )
    assert second.status_code == 202
    assert second.json()["job_id"] == first.json()["job_id"]
    assert len(memory_store.ledger.reservations) == 1


async def test_candidates_list_filters_and_paginates(
    client: AsyncClient, memory_store: InMemoryStore, project_id: uuid.UUID
) -> None:
    snapshot = await _seed_snapshot(memory_store, project_id)
    low = _candidate(project_id, snapshot.id, status=CandidateStatus.SCREENED, score=40.0)
    high = _candidate(
        project_id,
        snapshot.id,
        status=CandidateStatus.SHORTLISTED,
        score=88.0,
        strategy=StrategyName.DOMAIN_TRANSFER,
    )
    for candidate in (low, high):
        await memory_store.candidates.create(candidate)

    everything = await client.get(
        f"/v1/projects/{project_id}/candidates", headers=_headers(role="reader")
    )
    assert everything.status_code == 200
    assert [item["id"] for item in everything.json()["items"]] == [str(high.id), str(low.id)]
    assert everything.json()["snapshot_id"] == str(snapshot.id)

    shortlisted = await client.get(
        f"/v1/projects/{project_id}/candidates",
        params={"status": "shortlisted"},
        headers=_headers(role="reader"),
    )
    assert [item["id"] for item in shortlisted.json()["items"]] == [str(high.id)]

    by_score = await client.get(
        f"/v1/projects/{project_id}/candidates",
        params={"min_score": 50},
        headers=_headers(role="reader"),
    )
    assert [item["id"] for item in by_score.json()["items"]] == [str(high.id)]

    first_page = await client.get(
        f"/v1/projects/{project_id}/candidates",
        params={"limit": 1},
        headers=_headers(role="reader"),
    )
    assert first_page.json()["next_cursor"] == "1"
    second_page = await client.get(
        f"/v1/projects/{project_id}/candidates",
        params={"limit": 1, "cursor": first_page.json()["next_cursor"]},
        headers=_headers(role="reader"),
    )
    assert [item["id"] for item in second_page.json()["items"]] == [str(low.id)]
    assert second_page.json()["next_cursor"] is None


async def test_disposition_shortlist_with_comparison_routes_to_replication(
    client: AsyncClient, memory_store: InMemoryStore, project_id: uuid.UUID
) -> None:
    snapshot = await _seed_snapshot(memory_store, project_id)
    candidate = _candidate(project_id, snapshot.id).model_copy(
        update={"abstain_reason": "earlier gate reason"}
    )
    await memory_store.candidates.create(candidate)
    comparison_id = str(uuid.uuid4())
    response = await client.post(
        f"/v1/projects/{project_id}/candidates/{candidate.id}/dispositions",
        json={
            "decision": "shortlisted",
            "reason": "prior work is close but not equivalent",
            "comparison_ids": [comparison_id],
        },
        headers=_headers(role="scientist"),
    )
    assert response.status_code == 200
    body = response.json()
    assert body["routed_to"] == "replication"
    assert body["candidate"]["status"] == "shortlisted"
    assert body["candidate"]["revision"] == 2
    stored = await memory_store.candidates.get(project_id, candidate.id)
    assert stored is not None and stored.status is CandidateStatus.SHORTLISTED
    assert stored.abstain_reason is None
    events = await memory_store.audit.list_for(project_id, candidate.id)
    assert len(events) == 1
    assert events[0].prior_revision == 1
    transition = json.loads(events[0].reason.split("transition=", 1)[1])
    assert transition["new_revision"] == 2
    assert transition["evidence_ids"] == [comparison_id]
    assert transition["actor"] == "actor-1"


async def test_disposition_duplicate_closes_candidate(
    client: AsyncClient, memory_store: InMemoryStore, project_id: uuid.UUID
) -> None:
    snapshot = await _seed_snapshot(memory_store, project_id)
    candidate = _candidate(project_id, snapshot.id)
    await memory_store.candidates.create(candidate)
    response = await client.post(
        f"/v1/projects/{project_id}/candidates/{candidate.id}/dispositions",
        json={"decision": "duplicate", "reason": "same experiment exists"},
        headers=_headers(role="research_director"),
    )
    assert response.status_code == 200
    assert response.json()["routed_to"] == "closed"
    stored = await memory_store.candidates.get(project_id, candidate.id)
    assert stored is not None
    assert stored.abstain_reason == "same experiment exists"


async def test_disposition_rejects_bad_decision_and_empty_reason(
    client: AsyncClient, memory_store: InMemoryStore, project_id: uuid.UUID
) -> None:
    snapshot = await _seed_snapshot(memory_store, project_id)
    candidate = _candidate(project_id, snapshot.id)
    await memory_store.candidates.create(candidate)
    bad_decision = await client.post(
        f"/v1/projects/{project_id}/candidates/{candidate.id}/dispositions",
        json={"decision": "made_up", "reason": "because"},
        headers=_headers(role="scientist", key="k1"),
    )
    assert bad_decision.status_code == 422
    assert bad_decision.json()["field"] == "decision"
    empty_reason = await client.post(
        f"/v1/projects/{project_id}/candidates/{candidate.id}/dispositions",
        json={"decision": "shortlisted", "reason": "  "},
        headers=_headers(role="scientist", key="k2"),
    )
    assert empty_reason.status_code == 422
    assert empty_reason.json()["field"] == "reason"


async def test_disposition_unknown_candidate_is_404(
    client: AsyncClient, project_id: uuid.UUID
) -> None:
    response = await client.post(
        f"/v1/projects/{project_id}/candidates/{uuid.uuid4()}/dispositions",
        json={"decision": "shortlisted", "reason": "ok"},
        headers=_headers(role="scientist"),
    )
    assert response.status_code == 404


async def test_disposition_requires_a_permitted_role(
    client: AsyncClient, memory_store: InMemoryStore, project_id: uuid.UUID
) -> None:
    snapshot = await _seed_snapshot(memory_store, project_id)
    candidate = _candidate(project_id, snapshot.id)
    await memory_store.candidates.create(candidate)
    response = await client.post(
        f"/v1/projects/{project_id}/candidates/{candidate.id}/dispositions",
        json={"decision": "shortlisted", "reason": "ok"},
        headers=_headers(role="reader"),
    )
    assert response.status_code == 403


async def test_protocol_draft_returns_issues_per_field(
    client: AsyncClient, project_id: uuid.UUID
) -> None:
    complete = await client.post(
        f"/v1/projects/{project_id}/protocols",
        json=_protocol_fields(),
        headers=_headers(role="scientist", key="p1"),
    )
    assert complete.status_code == 201
    assert complete.json()["validation_issues"] == []
    assert complete.json()["protocol"]["status"] == "draft"

    fields = _protocol_fields()
    del fields["independent_reviewer"]
    del fields["population"]
    partial = await client.post(
        f"/v1/projects/{project_id}/protocols",
        json=fields,
        headers=_headers(role="scientist", key="p2"),
    )
    assert partial.status_code == 201
    reported = {issue["field"] for issue in partial.json()["validation_issues"]}
    assert reported == {"independent_reviewer", "population"}


async def test_protocol_draft_core_missing_is_422(
    client: AsyncClient, project_id: uuid.UUID
) -> None:
    fields = _protocol_fields()
    del fields["hypothesis"]
    response = await client.post(
        f"/v1/projects/{project_id}/protocols",
        json=fields,
        headers=_headers(role="scientist"),
    )
    assert response.status_code == 422
    assert response.json()["code"] == "protocol_incomplete"
    assert response.json()["field"] == "hypothesis"


async def test_protocol_draft_requires_a_permitted_role(
    client: AsyncClient, project_id: uuid.UUID
) -> None:
    response = await client.post(
        f"/v1/projects/{project_id}/protocols",
        json=_protocol_fields(),
        headers=_headers(role="curator"),
    )
    assert response.status_code == 403


async def test_register_protocol_is_immutable_and_idempotent(
    client: AsyncClient, memory_store: InMemoryStore, project_id: uuid.UUID
) -> None:
    protocol = Protocol(
        project_id=project_id,
        actor="scientist-1",
        provenance=Provenance(source="fixture"),
        hypothesis="Identity-preserving summaries reduce stale decisions.",
        protocol_version=1,
        primary_endpoint="stale_decision_rate",
        controls=("length-matched summary",),
        split_digest="a" * 64,
        seeds=(11,),
        analysis_plan="paired bootstrap",
        cost_cap_usd=120.0,
    )
    await memory_store.protocols.create(protocol)
    payload = {"approval_digest": protocol_content_digest(protocol), "authorized_ceiling_usd": 100.0}

    denied = await client.post(
        f"/v1/projects/{project_id}/protocols/{protocol.id}/register",
        json=payload,
        headers=_headers(role="scientist", key="r0"),
    )
    assert denied.status_code == 403

    first = await client.post(
        f"/v1/projects/{project_id}/protocols/{protocol.id}/register",
        json=payload,
        headers=_headers(key="r1"),
    )
    assert first.status_code == 200
    registered = first.json()["protocol"]
    assert registered["status"] == "registered"
    assert registered["revision"] == 2

    replay = await client.post(
        f"/v1/projects/{project_id}/protocols/{protocol.id}/register",
        json=payload,
        headers=_headers(key="r2"),
    )
    assert replay.status_code == 200
    assert replay.json()["registered_at"] == first.json()["registered_at"]
    stored = await memory_store.protocols.get(project_id, protocol.id)
    assert stored is not None and stored.revision == 2

    conflicting = await client.post(
        f"/v1/projects/{project_id}/protocols/{protocol.id}/register",
        json={"approval_digest": "e" * 64, "authorized_ceiling_usd": 100.0},
        headers=_headers(key="r3"),
    )
    assert conflicting.status_code == 409
    assert conflicting.json()["code"] == "already_registered"


async def test_register_protocol_requires_digest_and_ceiling(
    client: AsyncClient, memory_store: InMemoryStore, project_id: uuid.UUID
) -> None:
    protocol = Protocol(
        project_id=project_id,
        actor="scientist-1",
        provenance=Provenance(source="fixture"),
        hypothesis="h",
        protocol_version=1,
        primary_endpoint="e",
        controls=("c",),
        split_digest="a" * 64,
        seeds=(1,),
        analysis_plan="plan",
        cost_cap_usd=1.0,
    )
    await memory_store.protocols.create(protocol)
    response = await client.post(
        f"/v1/projects/{project_id}/protocols/{protocol.id}/register",
        json={"approval_digest": "f" * 64},
        headers=_headers(),
    )
    assert response.status_code == 422
    assert response.json()["field"] == "authorized_ceiling_usd"


async def test_register_unknown_protocol_is_404(
    client: AsyncClient, project_id: uuid.UUID
) -> None:
    response = await client.post(
        f"/v1/projects/{project_id}/protocols/{uuid.uuid4()}/register",
        json={"approval_digest": "f" * 64, "authorized_ceiling_usd": 10.0},
        headers=_headers(),
    )
    assert response.status_code == 404


async def test_closed_candidate_cannot_reopen(
    client: AsyncClient, memory_store: InMemoryStore, project_id: uuid.UUID
) -> None:
    snapshot = await _seed_snapshot(memory_store, project_id)
    candidate = _candidate(project_id, snapshot.id, status=CandidateStatus.DUPLICATE)
    await memory_store.candidates.create(candidate)
    response = await client.post(
        f"/v1/projects/{project_id}/candidates/{candidate.id}/dispositions",
        json={"decision": "shortlisted", "reason": "reopen it"},
        headers=_headers(role="scientist"),
    )
    assert response.status_code == 409
    assert response.json()["code"] == "invalid_transition"
    stored = await memory_store.candidates.get(project_id, candidate.id)
    assert stored is not None and stored.status is CandidateStatus.DUPLICATE


async def test_incomplete_protocol_cannot_register(
    client: AsyncClient, memory_store: InMemoryStore, project_id: uuid.UUID
) -> None:
    fields = _protocol_fields()
    del fields["independent_reviewer"]
    created = await client.post(
        f"/v1/projects/{project_id}/protocols",
        json=fields,
        headers=_headers(role="scientist", key="inc-1"),
    )
    assert created.status_code == 201
    protocol_id = created.json()["protocol"]["id"]
    response = await client.post(
        f"/v1/projects/{project_id}/protocols/{protocol_id}/register",
        json={"approval_digest": "a" * 64, "authorized_ceiling_usd": 5.0},
        headers=_headers(key="inc-2"),
    )
    assert response.status_code == 422
    assert response.json()["code"] == "protocol_incomplete"
    assert response.json()["field"] == "independent_reviewer"


async def test_reservation_is_deterministic_when_the_idempotency_cache_is_lost(
    client: AsyncClient, memory_store: InMemoryStore, project_id: uuid.UUID
) -> None:
    snapshot = await _seed_snapshot(memory_store, project_id)
    first = await client.post(
        f"/v1/projects/{project_id}/discovery-runs",
        json=_run_payload(snapshot.id),
        headers=_headers(),
    )
    memory_store.idempotency = InMemoryIdempotency()
    second = await client.post(
        f"/v1/projects/{project_id}/discovery-runs",
        json=_run_payload(snapshot.id),
        headers=_headers(),
    )
    assert second.status_code == 202
    assert second.json()["job_id"] == first.json()["job_id"]
    assert len(memory_store.ledger.reservations) == 1
    logs, _ = await memory_store.search_logs.list(project_id)
    assert len(logs) == 1


async def test_failed_job_record_releases_the_reservation(
    client: AsyncClient,
    memory_store: InMemoryStore,
    project_id: uuid.UUID,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    snapshot = await _seed_snapshot(memory_store, project_id)

    async def boom(record: object) -> None:
        raise RuntimeError("disk full")

    monkeypatch.setattr(memory_store.search_logs, "create", boom)
    with pytest.raises(RuntimeError):
        await client.post(
            f"/v1/projects/{project_id}/discovery-runs",
            json=_run_payload(snapshot.id),
            headers=_headers(),
        )
    assert memory_store.ledger.reservations == {}


async def test_idempotency_is_project_scoped(
    client: AsyncClient, memory_store: InMemoryStore, project_id: uuid.UUID
) -> None:
    other_project = uuid.uuid4()
    snapshot_a = await _seed_snapshot(memory_store, project_id)
    snapshot_b = await _seed_snapshot(memory_store, other_project)
    first = await client.post(
        f"/v1/projects/{project_id}/discovery-runs",
        json=_run_payload(snapshot_a.id),
        headers=_headers(),
    )
    second = await client.post(
        f"/v1/projects/{other_project}/discovery-runs",
        json=_run_payload(snapshot_b.id),
        headers=_headers(),
    )
    assert first.status_code == 202
    assert second.status_code == 202
    assert first.json()["job_id"] != second.json()["job_id"]
    assert len(memory_store.ledger.reservations) == 2


async def test_candidates_snapshot_id_is_null_when_the_page_mixes_snapshots(
    client: AsyncClient, memory_store: InMemoryStore, project_id: uuid.UUID
) -> None:
    snapshot_a = await _seed_snapshot(memory_store, project_id)
    snapshot_b = await _seed_snapshot(memory_store, project_id)
    await memory_store.candidates.create(_candidate(project_id, snapshot_a.id, score=10.0))
    await memory_store.candidates.create(_candidate(project_id, snapshot_b.id, score=20.0))
    mixed = await client.get(
        f"/v1/projects/{project_id}/candidates", headers=_headers(role="reader")
    )
    assert mixed.json()["snapshot_id"] is None
    filtered = await client.get(
        f"/v1/projects/{project_id}/candidates",
        params={"snapshot_id": str(snapshot_a.id)},
        headers=_headers(role="reader"),
    )
    assert filtered.json()["snapshot_id"] == str(snapshot_a.id)
