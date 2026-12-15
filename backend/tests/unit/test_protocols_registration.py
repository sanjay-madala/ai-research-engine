from __future__ import annotations

import uuid

import pytest

from app.discovery.protocols import (
    ProtocolRegistrationRequest,
    plan_registration,
    protocol_content_digest,
)
from app.domain.errors import Conflict, InvalidScientificInput
from app.domain.types import Protocol, ProtocolStatus, Provenance

PROJECT = uuid.uuid4()


def _protocol(status: ProtocolStatus = ProtocolStatus.DRAFT, approval_digest: str | None = None) -> Protocol:
    return Protocol(
        project_id=PROJECT,
        actor="scientist-1",
        provenance=Provenance(source="fixture"),
        hypothesis="Identity-preserving summaries reduce stale decisions.",
        protocol_version=1,
        primary_endpoint="stale_decision_rate",
        controls=("length-matched summary", "no summary"),
        split_digest="a" * 64,
        seeds=(11, 23),
        analysis_plan="paired bootstrap over scenario families",
        cost_cap_usd=120.0,
        approval_digest=approval_digest,
        status=status,
    )


def test_registering_a_draft_makes_it_immutable() -> None:
    protocol = _protocol()
    plan = plan_registration(
        protocol,
        ProtocolRegistrationRequest(
            approval_digest=protocol_content_digest(protocol), authorized_ceiling_usd=100.0
        ),
    )
    assert plan.idempotent is False
    assert plan.protocol.status is ProtocolStatus.REGISTERED
    assert plan.protocol.revision == 2
    assert plan.protocol.approval_digest is not None
    assert plan.registered_at is not None


def test_replaying_the_same_payload_is_idempotent() -> None:
    protocol = _protocol()
    request = ProtocolRegistrationRequest(
        approval_digest=protocol_content_digest(protocol), authorized_ceiling_usd=100.0
    )
    registered = plan_registration(protocol, request).protocol
    replay = plan_registration(registered, request)
    assert replay.idempotent is True
    assert replay.protocol is registered


def test_a_different_digest_conflicts() -> None:
    protocol = _protocol()
    registered = plan_registration(
        protocol,
        ProtocolRegistrationRequest(
            approval_digest=protocol_content_digest(protocol), authorized_ceiling_usd=100.0
        ),
    ).protocol
    with pytest.raises(Conflict) as excinfo:
        plan_registration(
            registered,
            ProtocolRegistrationRequest(approval_digest="e" * 64, authorized_ceiling_usd=100.0),
        )
    assert excinfo.value.code == "already_registered"


def test_a_different_ceiling_conflicts() -> None:
    protocol = _protocol()
    digest = protocol_content_digest(protocol)
    registered = plan_registration(
        protocol,
        ProtocolRegistrationRequest(approval_digest=digest, authorized_ceiling_usd=100.0),
    ).protocol
    with pytest.raises(Conflict):
        plan_registration(
            registered,
            ProtocolRegistrationRequest(approval_digest="f" * 64, authorized_ceiling_usd=50.0),
        )


def test_digest_and_ceiling_are_required() -> None:
    with pytest.raises(InvalidScientificInput) as digest:
        plan_registration(_protocol(), ProtocolRegistrationRequest(authorized_ceiling_usd=10.0))
    assert digest.value.field == "approval_digest"
    with pytest.raises(InvalidScientificInput) as ceiling:
        plan_registration(
            _protocol(),
            ProtocolRegistrationRequest(approval_digest=protocol_content_digest(_protocol())),
        )
    assert ceiling.value.field == "authorized_ceiling_usd"


def test_negative_ceiling_is_rejected() -> None:
    protocol = _protocol()
    with pytest.raises(InvalidScientificInput) as excinfo:
        plan_registration(
            protocol,
            ProtocolRegistrationRequest(
                approval_digest=protocol_content_digest(protocol), authorized_ceiling_usd=-5.0
            ),
        )
    assert excinfo.value.field == "authorized_ceiling_usd"


def test_approval_digest_must_match_protocol_contents() -> None:
    with pytest.raises(InvalidScientificInput) as excinfo:
        plan_registration(
            _protocol(),
            ProtocolRegistrationRequest(approval_digest="f" * 64, authorized_ceiling_usd=100.0),
        )
    assert excinfo.value.code == "approval_digest_mismatch"
    assert excinfo.value.field == "approval_digest"


def test_digest_of_a_different_protocol_is_rejected() -> None:
    other = _protocol().model_copy(update={"primary_endpoint": "accuracy"})
    with pytest.raises(InvalidScientificInput):
        plan_registration(
            _protocol(),
            ProtocolRegistrationRequest(
                approval_digest=protocol_content_digest(other), authorized_ceiling_usd=100.0
            ),
        )


def test_sub_cent_ceiling_difference_is_not_idempotent() -> None:
    protocol = _protocol()
    digest = protocol_content_digest(protocol)
    registered = plan_registration(
        protocol,
        ProtocolRegistrationRequest(approval_digest=digest, authorized_ceiling_usd=100.004),
    ).protocol
    with pytest.raises(Conflict):
        plan_registration(
            registered,
            ProtocolRegistrationRequest(approval_digest=digest, authorized_ceiling_usd=100.0),
        )
