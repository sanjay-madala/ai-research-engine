from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime

import pytest
from httpx import ASGITransport, AsyncClient

from app.api.routes import evidence_routes
from app.domain.types import (
    Claim,
    ClaimType,
    Criticism,
    DecisionCategory,
    DecisionLabelSource,
    EvidenceSpan,
    Mode,
    ObjectionCode,
    Provenance,
    Relation,
    RelationPredicate,
    Snapshot,
    Submission,
    Version,
    Work,
)
from app.main import create_app
from app.store.replay_guard import record_hash
from tests.support.memory_store import InMemoryStore

PROVENANCE = Provenance(source="fixture")


@pytest.fixture
async def evidence_client(memory_store: InMemoryStore) -> AsyncIterator[AsyncClient]:
    app = create_app()
    app.include_router(evidence_routes.router, prefix="/v1")
    app.state.store = memory_store
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


def _work(project_id: uuid.UUID) -> Work:
    return Work(
        project_id=project_id,
        actor="curator",
        provenance=PROVENANCE,
        canonical_id="arxiv:1234.5678",
    )


def _version(
    project_id: uuid.UUID,
    work_id: uuid.UUID,
    revision: str = "v1",
    public_time: datetime | None = None,
) -> Version:
    return Version(
        project_id=project_id,
        actor="librarian",
        provenance=PROVENANCE,
        work_id=work_id,
        source="arxiv",
        external_id="1234.5678",
        source_revision=revision,
        public_time=public_time,
        digest="a" * 64,
    )


def _claim(project_id: uuid.UUID, version_id: uuid.UUID, text: str) -> Claim:
    return Claim(
        project_id=project_id,
        actor="librarian",
        provenance=PROVENANCE,
        version_id=version_id,
        claim_type=ClaimType.OBSERVATION,
        text=text,
    )


def _span(project_id: uuid.UUID, version_id: uuid.UUID, locator: str) -> EvidenceSpan:
    return EvidenceSpan(
        project_id=project_id,
        actor="librarian",
        provenance=PROVENANCE,
        version_id=version_id,
        locator=locator,
        artifact_digest="a" * 64,
        text_digest="b" * 64,
        extractor="fixture",
    )


def _criticism(
    project_id: uuid.UUID,
    claim_id: uuid.UUID,
    evidence_ids: tuple[uuid.UUID, ...] = (),
    response_ids: tuple[uuid.UUID, ...] = (),
) -> Criticism:
    return Criticism(
        project_id=project_id,
        actor="reviewer-pipeline",
        provenance=PROVENANCE,
        source_note="review-1#issue-1",
        speaker_type="reviewer",
        claim_ids=(claim_id,),
        taxonomy=(ObjectionCode.STAT,),
        severity=2,
        agreement=1,
        confidence=2,
        response_ids=response_ids,
        evidence_ids=evidence_ids,
    )


def _author_reply(
    project_id: uuid.UUID, claim_ids: tuple[uuid.UUID, ...] = ()
) -> Criticism:
    return Criticism(
        project_id=project_id,
        actor="author",
        provenance=PROVENANCE,
        source_note="reply-1",
        speaker_type="author",
        claim_ids=claim_ids,
        taxonomy=(),
        severity=0,
        agreement=0,
        confidence=1,
    )


def _submission(
    project_id: uuid.UUID,
    version_id: uuid.UUID,
    *,
    original_decision: str = "Reject: lacks novelty (Poster)",
    available: bool = True,
) -> Submission:
    return Submission(
        project_id=project_id,
        actor="curator",
        provenance=PROVENANCE,
        version_id=version_id,
        venue="ICLR 2026",
        year=2026,
        original_decision=original_decision,
        normalized_decision=DecisionCategory.PEER_REVIEWED_REJECTION,
        label_source=DecisionLabelSource.VENUE_VERIFIED,
        decision_available=available,
    )


def _relation(
    project_id: uuid.UUID,
    subject: uuid.UUID,
    predicate: RelationPredicate,
    obj: uuid.UUID,
) -> Relation:
    return Relation(
        project_id=project_id,
        actor="curator",
        provenance=PROVENANCE,
        subject_id=subject,
        predicate=predicate,
        object_id=obj,
    )


async def test_timeline_returns_ordered_versions_and_claim_differences(
    evidence_client: AsyncClient, memory_store: InMemoryStore, project_id: uuid.UUID
) -> None:
    work = await memory_store.works.create(_work(project_id))
    first = await memory_store.versions.create(
        _version(project_id, work.id, "v1", datetime(2026, 1, 1, tzinfo=UTC))
    )
    second = await memory_store.versions.create(
        _version(project_id, work.id, "v2", datetime(2026, 2, 1, tzinfo=UTC))
    )
    earlier_claim = await memory_store.claims.create(
        _claim(project_id, first.id, "Accuracy improves by 2 pp on ImageNet.")
    )
    await memory_store.claims.create(
        _claim(project_id, second.id, "Accuracy improves by 3 pp on ImageNet.")
    )
    response = await evidence_client.get(
        f"/v1/projects/{project_id}/works/{work.id}/timeline",
        headers={"X-Actor": "reader", "X-Role": "reader"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["work_id"] == str(work.id)
    assert [version["id"] for version in body["versions"]] == [str(first.id), str(second.id)]
    assert len(body["claim_differences"]) == 1
    difference = body["claim_differences"][0]
    assert difference["earlier_claim_id"] == str(earlier_claim.id)
    assert difference["status"] == "corrected"


async def test_timeline_rejects_an_unknown_work(
    evidence_client: AsyncClient, project_id: uuid.UUID
) -> None:
    response = await evidence_client.get(
        f"/v1/projects/{project_id}/works/{uuid.uuid4()}/timeline",
        headers={"X-Actor": "reader", "X-Role": "reader"},
    )
    assert response.status_code == 404
    assert response.json()["code"] == "not_found"


async def test_claim_evidence_separates_support_from_objections(
    evidence_client: AsyncClient, memory_store: InMemoryStore, project_id: uuid.UUID
) -> None:
    work = await memory_store.works.create(_work(project_id))
    version = await memory_store.versions.create(_version(project_id, work.id))
    supporting = await memory_store.evidence_spans.create(
        _span(project_id, version.id, "section-0/paragraph-1")
    )
    opposing = await memory_store.evidence_spans.create(
        _span(project_id, version.id, "review-1#issue-1")
    )
    claim = await memory_store.claims.create(
        Claim(
            project_id=project_id,
            actor="librarian",
            provenance=PROVENANCE,
            version_id=version.id,
            claim_type=ClaimType.OBSERVATION,
            text="Accuracy improves by 2 pp.",
            evidence_ids=(supporting.id,),
        )
    )
    objection = await memory_store.criticisms.create(
        _criticism(project_id, claim.id, evidence_ids=(opposing.id,))
    )
    response = await evidence_client.get(
        f"/v1/projects/{project_id}/claims/{claim.id}/evidence",
        headers={"X-Actor": "reader", "X-Role": "reader"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["claim"]["id"] == str(claim.id)
    assert [span["id"] for span in body["supporting"]] == [str(supporting.id)]
    assert [span["id"] for span in body["opposing"]] == [str(opposing.id)]
    assert [crit["id"] for crit in body["objections"]] == [str(objection.id)]


async def test_claim_evidence_includes_opposing_spans_from_challenges(
    evidence_client: AsyncClient, memory_store: InMemoryStore, project_id: uuid.UUID
) -> None:
    work = await memory_store.works.create(_work(project_id))
    version = await memory_store.versions.create(_version(project_id, work.id))
    claim = await memory_store.claims.create(_claim(project_id, version.id, "Gating helps."))
    span = await memory_store.evidence_spans.create(_span(project_id, version.id, "section-1/paragraph-2"))
    challenger = uuid.uuid4()
    await memory_store.relations.create(
        Relation(
            project_id=project_id,
            actor="curator",
            provenance=PROVENANCE,
            subject_id=challenger,
            predicate=RelationPredicate.CHALLENGES,
            object_id=claim.id,
            opposing_span_ids=(span.id,),
        )
    )
    response = await evidence_client.get(
        f"/v1/projects/{project_id}/claims/{claim.id}/evidence",
        headers={"X-Actor": "reader", "X-Role": "reader"},
    )
    body = response.json()
    assert [s["id"] for s in body["opposing"]] == [str(span.id)]


async def test_adjudication_records_verdict_reason_and_evidence(
    evidence_client: AsyncClient, memory_store: InMemoryStore, project_id: uuid.UUID
) -> None:
    relation = await memory_store.relations.create(
        _relation(project_id, uuid.uuid4(), RelationPredicate.DEPENDS_ON, uuid.uuid4())
    )
    span = uuid.uuid4()
    response = await evidence_client.post(
        f"/v1/projects/{project_id}/relations/{relation.id}/adjudications",
        headers={
            "X-Actor": "curator-1",
            "X-Role": "curator",
            "Idempotency-Key": "adj-1",
            "If-Match-Revision": "1",
        },
        json={"verdict": "verified", "reason": "checked against Table 2", "evidence_ids": [str(span)]},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["relation"]["status"] == "verified"
    assert body["relation"]["revision"] == 2
    assert body["relation"]["verifier"] == "curator-1"
    assert body["relation"]["supporting_span_ids"] == [str(span)]
    assert body["stale_dependants"] == []
    events = await memory_store.audit.list_for(project_id, relation.id)
    assert len(events) == 1
    assert events[0].reason == "checked against Table 2"
    assert events[0].operation == "adjudicate"


async def test_rejected_adjudication_returns_stale_dependants(
    evidence_client: AsyncClient, memory_store: InMemoryStore, project_id: uuid.UUID
) -> None:
    subject, obj = uuid.uuid4(), uuid.uuid4()
    relation = await memory_store.relations.create(
        _relation(project_id, subject, RelationPredicate.DEPENDS_ON, obj)
    )
    dependant = uuid.uuid4()
    await memory_store.relations.create(
        _relation(project_id, dependant, RelationPredicate.DEPENDS_ON, subject)
    )
    response = await evidence_client.post(
        f"/v1/projects/{project_id}/relations/{relation.id}/adjudications",
        headers={
            "X-Actor": "curator-1",
            "X-Role": "curator",
            "Idempotency-Key": "adj-2",
            "If-Match-Revision": "1",
        },
        json={"verdict": "rejected", "reason": "the dependency does not hold", "evidence_ids": []},
    )
    assert response.status_code == 200
    stale = response.json()["stale_dependants"]
    assert [item["id"] for item in stale] == [str(dependant)]


async def test_adjudication_revision_conflict(
    evidence_client: AsyncClient, memory_store: InMemoryStore, project_id: uuid.UUID
) -> None:
    relation = await memory_store.relations.create(
        _relation(project_id, uuid.uuid4(), RelationPredicate.DEPENDS_ON, uuid.uuid4())
    )
    response = await evidence_client.post(
        f"/v1/projects/{project_id}/relations/{relation.id}/adjudications",
        headers={
            "X-Actor": "curator-1",
            "X-Role": "curator",
            "Idempotency-Key": "adj-3",
            "If-Match-Revision": "7",
        },
        json={"verdict": "verified", "reason": "ok", "evidence_ids": []},
    )
    assert response.status_code == 409
    assert response.json()["code"] == "revision_conflict"


async def test_adjudication_is_role_checked(
    evidence_client: AsyncClient, memory_store: InMemoryStore, project_id: uuid.UUID
) -> None:
    relation = await memory_store.relations.create(
        _relation(project_id, uuid.uuid4(), RelationPredicate.DEPENDS_ON, uuid.uuid4())
    )
    response = await evidence_client.post(
        f"/v1/projects/{project_id}/relations/{relation.id}/adjudications",
        headers={
            "X-Actor": "reader-1",
            "X-Role": "reader",
            "Idempotency-Key": "adj-4",
            "If-Match-Revision": "1",
        },
        json={"verdict": "verified", "reason": "ok", "evidence_ids": []},
    )
    assert response.status_code == 403
    assert response.json()["code"] == "role_denied"


async def test_idempotent_replay_has_no_duplicate_side_effects(
    evidence_client: AsyncClient, memory_store: InMemoryStore, project_id: uuid.UUID
) -> None:
    relation = await memory_store.relations.create(
        _relation(project_id, uuid.uuid4(), RelationPredicate.DEPENDS_ON, uuid.uuid4())
    )
    headers = {
        "X-Actor": "curator-1",
        "X-Role": "curator",
        "Idempotency-Key": "adj-5",
        "If-Match-Revision": "1",
    }
    payload = {"verdict": "verified", "reason": "ok", "evidence_ids": []}
    first = await evidence_client.post(
        f"/v1/projects/{project_id}/relations/{relation.id}/adjudications",
        headers=headers,
        json=payload,
    )
    second = await evidence_client.post(
        f"/v1/projects/{project_id}/relations/{relation.id}/adjudications",
        headers=headers,
        json=payload,
    )
    assert first.status_code == second.status_code == 200
    assert first.json() == second.json()
    stored = await memory_store.relations.get(project_id, relation.id)
    assert stored is not None and stored.revision == 2
    assert len(await memory_store.audit.list_for(project_id, relation.id)) == 1


async def test_replayed_key_with_a_different_request_conflicts(
    evidence_client: AsyncClient, memory_store: InMemoryStore, project_id: uuid.UUID
) -> None:
    relation = await memory_store.relations.create(
        _relation(project_id, uuid.uuid4(), RelationPredicate.DEPENDS_ON, uuid.uuid4())
    )
    headers = {
        "X-Actor": "curator-1",
        "X-Role": "curator",
        "Idempotency-Key": "adj-6",
        "If-Match-Revision": "1",
    }
    await evidence_client.post(
        f"/v1/projects/{project_id}/relations/{relation.id}/adjudications",
        headers=headers,
        json={"verdict": "verified", "reason": "ok", "evidence_ids": []},
    )
    response = await evidence_client.post(
        f"/v1/projects/{project_id}/relations/{relation.id}/adjudications",
        headers=headers,
        json={"verdict": "rejected", "reason": "changed my mind", "evidence_ids": []},
    )
    assert response.status_code == 409
    assert response.json()["code"] == "idempotency_conflict"


async def test_adjudication_verdict_must_be_a_final_status(
    evidence_client: AsyncClient, memory_store: InMemoryStore, project_id: uuid.UUID
) -> None:
    relation = await memory_store.relations.create(
        _relation(project_id, uuid.uuid4(), RelationPredicate.DEPENDS_ON, uuid.uuid4())
    )
    response = await evidence_client.post(
        f"/v1/projects/{project_id}/relations/{relation.id}/adjudications",
        headers={
            "X-Actor": "curator-1",
            "X-Role": "curator",
            "Idempotency-Key": "adj-7",
            "If-Match-Revision": "1",
        },
        json={"verdict": "proposed", "reason": "ok", "evidence_ids": []},
    )
    assert response.status_code == 422
    assert response.json()["code"] == "invalid_verdict"


async def test_adjudication_requires_an_idempotency_key(
    evidence_client: AsyncClient, memory_store: InMemoryStore, project_id: uuid.UUID
) -> None:
    relation = await memory_store.relations.create(
        _relation(project_id, uuid.uuid4(), RelationPredicate.DEPENDS_ON, uuid.uuid4())
    )
    response = await evidence_client.post(
        f"/v1/projects/{project_id}/relations/{relation.id}/adjudications",
        headers={"X-Actor": "curator-1", "X-Role": "curator", "If-Match-Revision": "1"},
        json={"verdict": "verified", "reason": "ok", "evidence_ids": []},
    )
    assert response.status_code == 403
    assert response.json()["code"] == "missing_idempotency_key"


async def test_replay_by_a_different_actor_conflicts(
    evidence_client: AsyncClient, memory_store: InMemoryStore, project_id: uuid.UUID
) -> None:
    relation = await memory_store.relations.create(
        _relation(project_id, uuid.uuid4(), RelationPredicate.DEPENDS_ON, uuid.uuid4())
    )
    payload = {"verdict": "verified", "reason": "ok", "evidence_ids": []}
    first = await evidence_client.post(
        f"/v1/projects/{project_id}/relations/{relation.id}/adjudications",
        headers={
            "X-Actor": "curator-1",
            "X-Role": "curator",
            "Idempotency-Key": "adj-actor",
            "If-Match-Revision": "1",
        },
        json=payload,
    )
    assert first.status_code == 200
    second = await evidence_client.post(
        f"/v1/projects/{project_id}/relations/{relation.id}/adjudications",
        headers={
            "X-Actor": "curator-2",
            "X-Role": "curator",
            "Idempotency-Key": "adj-actor",
            "If-Match-Revision": "1",
        },
        json=payload,
    )
    assert second.status_code == 409
    assert second.json()["code"] == "idempotency_conflict"


async def test_replay_with_a_different_revision_header_conflicts(
    evidence_client: AsyncClient, memory_store: InMemoryStore, project_id: uuid.UUID
) -> None:
    relation = await memory_store.relations.create(
        _relation(project_id, uuid.uuid4(), RelationPredicate.DEPENDS_ON, uuid.uuid4())
    )
    payload = {"verdict": "verified", "reason": "ok", "evidence_ids": []}
    base_headers = {
        "X-Actor": "curator-1",
        "X-Role": "curator",
        "Idempotency-Key": "adj-revision",
    }
    first = await evidence_client.post(
        f"/v1/projects/{project_id}/relations/{relation.id}/adjudications",
        headers={**base_headers, "If-Match-Revision": "1"},
        json=payload,
    )
    assert first.status_code == 200
    second = await evidence_client.post(
        f"/v1/projects/{project_id}/relations/{relation.id}/adjudications",
        headers={**base_headers, "If-Match-Revision": "2"},
        json=payload,
    )
    assert second.status_code == 409
    assert second.json()["code"] == "idempotency_conflict"


async def test_claim_evidence_returns_the_official_decision_verbatim(
    evidence_client: AsyncClient, memory_store: InMemoryStore, project_id: uuid.UUID
) -> None:
    work = await memory_store.works.create(_work(project_id))
    version = await memory_store.versions.create(_version(project_id, work.id))
    claim = await memory_store.claims.create(_claim(project_id, version.id, "Gating helps."))
    await memory_store.submissions.create(
        _submission(project_id, version.id, original_decision="Reject: lacks novelty (Poster)")
    )
    response = await evidence_client.get(
        f"/v1/projects/{project_id}/claims/{claim.id}/evidence",
        headers={"X-Actor": "reader", "X-Role": "reader"},
    )
    assert response.json()["official_decision"] == "Reject: lacks novelty (Poster)"


async def test_official_decision_is_null_without_an_available_decision(
    evidence_client: AsyncClient, memory_store: InMemoryStore, project_id: uuid.UUID
) -> None:
    work = await memory_store.works.create(_work(project_id))
    version = await memory_store.versions.create(_version(project_id, work.id))
    claim = await memory_store.claims.create(_claim(project_id, version.id, "Gating helps."))
    await memory_store.submissions.create(
        _submission(project_id, version.id, original_decision="Withdrawn", available=False)
    )
    response = await evidence_client.get(
        f"/v1/projects/{project_id}/claims/{claim.id}/evidence",
        headers={"X-Actor": "reader", "X-Role": "reader"},
    )
    assert response.json()["official_decision"] is None


async def test_author_replies_are_returned_separately_from_objections(
    evidence_client: AsyncClient, memory_store: InMemoryStore, project_id: uuid.UUID
) -> None:
    work = await memory_store.works.create(_work(project_id))
    version = await memory_store.versions.create(_version(project_id, work.id))
    claim = await memory_store.claims.create(_claim(project_id, version.id, "Gating helps."))
    reply = await memory_store.criticisms.create(_author_reply(project_id))
    objection = await memory_store.criticisms.create(
        _criticism(project_id, claim.id, response_ids=(reply.id,))
    )
    response = await evidence_client.get(
        f"/v1/projects/{project_id}/claims/{claim.id}/evidence",
        headers={"X-Actor": "reader", "X-Role": "reader"},
    )
    body = response.json()
    assert [crit["id"] for crit in body["objections"]] == [str(objection.id)]
    assert [crit["id"] for crit in body["replies"]] == [str(reply.id)]
    assert all(crit["speaker_type"] == "author" for crit in body["replies"])


async def test_version_differences_classify_each_related_version(
    evidence_client: AsyncClient, memory_store: InMemoryStore, project_id: uuid.UUID
) -> None:
    work = await memory_store.works.create(_work(project_id))
    first = await memory_store.versions.create(
        _version(project_id, work.id, "v1", datetime(2026, 1, 1, tzinfo=UTC))
    )
    second = await memory_store.versions.create(
        _version(project_id, work.id, "v2", datetime(2026, 2, 1, tzinfo=UTC))
    )
    claim = await memory_store.claims.create(
        _claim(project_id, first.id, "Accuracy improves by 2 pp on ImageNet.")
    )
    await memory_store.claims.create(
        _claim(project_id, second.id, "Accuracy improves by 3 pp on ImageNet.")
    )
    response = await evidence_client.get(
        f"/v1/projects/{project_id}/claims/{claim.id}/evidence",
        headers={"X-Actor": "reader", "X-Role": "reader"},
    )
    differences = response.json()["version_differences"]
    assert len(differences) == 1
    assert differences[0]["version_id"] == str(second.id)
    assert differences[0]["status"] == "corrected"
    assert "numbers: 2 -> 3" in differences[0]["summary"]


async def test_claim_dropped_from_a_later_version_is_absent_but_open(
    evidence_client: AsyncClient, memory_store: InMemoryStore, project_id: uuid.UUID
) -> None:
    work = await memory_store.works.create(_work(project_id))
    first = await memory_store.versions.create(
        _version(project_id, work.id, "v1", datetime(2026, 1, 1, tzinfo=UTC))
    )
    second = await memory_store.versions.create(
        _version(project_id, work.id, "v2", datetime(2026, 2, 1, tzinfo=UTC))
    )
    claim = await memory_store.claims.create(
        _claim(project_id, first.id, "Ablation shows the gate matters.")
    )
    await memory_store.claims.create(
        _claim(project_id, second.id, "Ocean circulation models differ in their boundary conditions.")
    )
    response = await evidence_client.get(
        f"/v1/projects/{project_id}/claims/{claim.id}/evidence",
        headers={"X-Actor": "reader", "X-Role": "reader"},
    )
    difference = response.json()["version_differences"][0]
    assert difference["version_id"] == str(second.id)
    assert difference["status"] == "absent"
    assert "remains open" in difference["summary"]


async def test_version_differences_is_empty_for_a_single_version(
    evidence_client: AsyncClient, memory_store: InMemoryStore, project_id: uuid.UUID
) -> None:
    work = await memory_store.works.create(_work(project_id))
    version = await memory_store.versions.create(_version(project_id, work.id))
    claim = await memory_store.claims.create(_claim(project_id, version.id, "Gating helps."))
    response = await evidence_client.get(
        f"/v1/projects/{project_id}/claims/{claim.id}/evidence",
        headers={"X-Actor": "reader", "X-Role": "reader"},
    )
    assert response.json()["version_differences"] == []


async def test_one_version_difference_per_related_version(
    evidence_client: AsyncClient, memory_store: InMemoryStore, project_id: uuid.UUID
) -> None:
    work = await memory_store.works.create(_work(project_id))
    first = await memory_store.versions.create(
        _version(project_id, work.id, "v1", datetime(2026, 1, 1, tzinfo=UTC))
    )
    second = await memory_store.versions.create(
        _version(project_id, work.id, "v2", datetime(2026, 2, 1, tzinfo=UTC))
    )
    third = await memory_store.versions.create(
        _version(project_id, work.id, "v3", datetime(2026, 3, 1, tzinfo=UTC))
    )
    await memory_store.claims.create(
        _claim(project_id, first.id, "Accuracy improves by 2 pp on ImageNet.")
    )
    claim = await memory_store.claims.create(
        _claim(project_id, second.id, "Accuracy improves by 3 pp on ImageNet.")
    )
    await memory_store.claims.create(
        _claim(project_id, third.id, "Accuracy improves by 4 pp on ImageNet.")
    )
    response = await evidence_client.get(
        f"/v1/projects/{project_id}/claims/{claim.id}/evidence",
        headers={"X-Actor": "reader", "X-Role": "reader"},
    )
    differences = response.json()["version_differences"]
    assert [difference["version_id"] for difference in differences] == [str(first.id), str(third.id)]
    assert all(difference["status"] == "corrected" for difference in differences)
    assert differences[0]["summary"].startswith("v1 -> v2")
    assert differences[1]["summary"].startswith("v2 -> v3")


async def test_official_decision_resolves_through_the_version_family(
    evidence_client: AsyncClient, memory_store: InMemoryStore, project_id: uuid.UUID
) -> None:
    work = await memory_store.works.create(_work(project_id))
    root = await memory_store.versions.create(
        _version(project_id, work.id, "root", datetime(2026, 1, 1, tzinfo=UTC))
    )
    decision_version = await memory_store.versions.create(
        _version(project_id, work.id, "decision", datetime(2026, 1, 2, tzinfo=UTC))
    )
    claim = await memory_store.claims.create(_claim(project_id, root.id, "Gating helps."))
    await memory_store.submissions.create(
        _submission(
            project_id,
            decision_version.id,
            original_decision="Reject: lacks novelty (Poster)",
        )
    )
    response = await evidence_client.get(
        f"/v1/projects/{project_id}/claims/{claim.id}/evidence",
        headers={"X-Actor": "reader", "X-Role": "reader"},
    )
    assert response.json()["official_decision"] == "Reject: lacks novelty (Poster)"


async def test_official_decision_does_not_cross_work_families(
    evidence_client: AsyncClient, memory_store: InMemoryStore, project_id: uuid.UUID
) -> None:
    work = await memory_store.works.create(_work(project_id))
    root = await memory_store.versions.create(_version(project_id, work.id, "root"))
    claim = await memory_store.claims.create(_claim(project_id, root.id, "Gating helps."))
    other_work = await memory_store.works.create(
        Work(
            project_id=project_id,
            actor="curator",
            provenance=PROVENANCE,
            canonical_id="arxiv:9999.0001",
        )
    )
    other_version = await memory_store.versions.create(_version(project_id, other_work.id, "v1"))
    await memory_store.submissions.create(
        _submission(project_id, other_version.id, original_decision="Accept (Oral)")
    )
    response = await evidence_client.get(
        f"/v1/projects/{project_id}/claims/{claim.id}/evidence",
        headers={"X-Actor": "reader", "X-Role": "reader"},
    )
    assert response.json()["official_decision"] is None


async def test_concurrent_duplicate_adjudication_executes_once(
    evidence_client: AsyncClient, memory_store: InMemoryStore, project_id: uuid.UUID
) -> None:
    relation = await memory_store.relations.create(
        _relation(project_id, uuid.uuid4(), RelationPredicate.DEPENDS_ON, uuid.uuid4())
    )
    headers = {
        "X-Actor": "curator-1",
        "X-Role": "curator",
        "Idempotency-Key": "adj-concurrent",
        "If-Match-Revision": "1",
    }
    payload = {"verdict": "verified", "reason": "ok", "evidence_ids": []}
    url = f"/v1/projects/{project_id}/relations/{relation.id}/adjudications"
    first, second = await asyncio.gather(
        evidence_client.post(url, headers=headers, json=payload),
        evidence_client.post(url, headers=headers, json=payload),
    )
    assert first.status_code == second.status_code == 200
    assert first.json() == second.json()
    stored = await memory_store.relations.get(project_id, relation.id)
    assert stored is not None and stored.revision == 2
    assert len(await memory_store.audit.list_for(project_id, relation.id)) == 1


async def test_failed_adjudication_does_not_burn_the_idempotency_key(
    evidence_client: AsyncClient, memory_store: InMemoryStore, project_id: uuid.UUID
) -> None:
    relation = await memory_store.relations.create(
        _relation(project_id, uuid.uuid4(), RelationPredicate.DEPENDS_ON, uuid.uuid4())
    )
    url = f"/v1/projects/{project_id}/relations/{relation.id}/adjudications"
    payload = {"verdict": "verified", "reason": "ok", "evidence_ids": []}
    stale = await evidence_client.post(
        url,
        headers={
            "X-Actor": "curator-1",
            "X-Role": "curator",
            "Idempotency-Key": "adj-retry",
            "If-Match-Revision": "5",
        },
        json=payload,
    )
    assert stale.status_code == 409
    retried = await evidence_client.post(
        url,
        headers={
            "X-Actor": "curator-1",
            "X-Role": "curator",
            "Idempotency-Key": "adj-retry",
            "If-Match-Revision": "1",
        },
        json=payload,
    )
    assert retried.status_code == 200
    assert retried.json()["relation"]["revision"] == 2


def _snapshot(
    project_id: uuid.UUID,
    *,
    cutoff: datetime,
    records: tuple[Work | Version | Claim | Criticism | EvidenceSpan, ...],
    sealed: bool = True,
) -> Snapshot:
    return Snapshot(
        project_id=project_id,
        actor="curator",
        provenance=PROVENANCE,
        mode=Mode.HISTORICAL_REPLAY,
        permitted_record_ids=tuple(record.id for record in records),
        record_hashes={str(record.id): record_hash(record) for record in records},
        cutoff=cutoff,
        policy_version="test",
        index_version="test",
        manifest_digest="a" * 64,
        sealed_at=datetime(2026, 12, 16, tzinfo=UTC) if sealed else None,
    )


async def test_replay_snapshot_hides_a_post_cutoff_version_on_the_timeline(
    evidence_client: AsyncClient, memory_store: InMemoryStore, project_id: uuid.UUID
) -> None:
    work = await memory_store.works.create(_work(project_id))
    visible = await memory_store.versions.create(
        _version(project_id, work.id, "v1", datetime(2026, 1, 1, tzinfo=UTC))
    )
    later = await memory_store.versions.create(
        _version(project_id, work.id, "v2", datetime(2027, 6, 1, tzinfo=UTC))
    )
    snapshot = await memory_store.snapshots.create(
        _snapshot(
            project_id,
            cutoff=datetime(2027, 1, 1, tzinfo=UTC),
            records=(work, visible, later),
        )
    )
    headers = {"X-Actor": "reader", "X-Role": "reader"}
    live = await evidence_client.get(
        f"/v1/projects/{project_id}/works/{work.id}/timeline", headers=headers
    )
    assert [version["id"] for version in live.json()["versions"]] == [
        str(visible.id),
        str(later.id),
    ]
    replay = await evidence_client.get(
        f"/v1/projects/{project_id}/works/{work.id}/timeline?snapshot_id={snapshot.id}",
        headers=headers,
    )
    assert replay.status_code == 200
    assert [version["id"] for version in replay.json()["versions"]] == [str(visible.id)]


async def test_replay_snapshot_hides_a_non_permitted_claim(
    evidence_client: AsyncClient, memory_store: InMemoryStore, project_id: uuid.UUID
) -> None:
    work = await memory_store.works.create(_work(project_id))
    version = await memory_store.versions.create(
        _version(project_id, work.id, "v1", datetime(2026, 1, 1, tzinfo=UTC))
    )
    permitted = await memory_store.claims.create(
        _claim(project_id, version.id, "Accuracy improves by 2 pp.")
    )
    hidden = await memory_store.claims.create(
        _claim(project_id, version.id, "Latency drops by 10 ms.")
    )
    snapshot = await memory_store.snapshots.create(
        _snapshot(
            project_id,
            cutoff=datetime(2027, 1, 1, tzinfo=UTC),
            records=(work, version, permitted),
        )
    )
    headers = {"X-Actor": "reader", "X-Role": "reader"}
    shown = await evidence_client.get(
        f"/v1/projects/{project_id}/claims/{permitted.id}/evidence?snapshot_id={snapshot.id}",
        headers=headers,
    )
    assert shown.status_code == 200
    assert shown.json()["claim"]["id"] == str(permitted.id)
    concealed = await evidence_client.get(
        f"/v1/projects/{project_id}/claims/{hidden.id}/evidence?snapshot_id={snapshot.id}",
        headers=headers,
    )
    assert concealed.status_code == 404
    assert concealed.json()["code"] == "not_found"


async def test_replay_snapshot_must_be_sealed(
    evidence_client: AsyncClient, memory_store: InMemoryStore, project_id: uuid.UUID
) -> None:
    work = await memory_store.works.create(_work(project_id))
    snapshot = await memory_store.snapshots.create(
        _snapshot(
            project_id,
            cutoff=datetime(2027, 1, 1, tzinfo=UTC),
            records=(work,),
            sealed=False,
        )
    )
    response = await evidence_client.get(
        f"/v1/projects/{project_id}/works/{work.id}/timeline?snapshot_id={snapshot.id}",
        headers={"X-Actor": "reader", "X-Role": "reader"},
    )
    assert response.status_code == 422
    assert response.json()["code"] == "snapshot_unsealed"


async def test_unknown_snapshot_is_not_found(
    evidence_client: AsyncClient, memory_store: InMemoryStore, project_id: uuid.UUID
) -> None:
    work = await memory_store.works.create(_work(project_id))
    response = await evidence_client.get(
        f"/v1/projects/{project_id}/works/{work.id}/timeline?snapshot_id={uuid.uuid4()}",
        headers={"X-Actor": "reader", "X-Role": "reader"},
    )
    assert response.status_code == 404
    assert response.json()["code"] == "not_found"
