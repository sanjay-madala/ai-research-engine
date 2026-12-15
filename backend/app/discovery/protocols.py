"""Protocol validation and immutable registration (spec section 10.1).

A protocol draft collects issues per field for every missing required field.
Registration is immutable: the stored approval digest covers the client digest
and the authorized ceiling, so an exact replay is idempotent and any different
payload conflicts.
"""

from __future__ import annotations

import hashlib
import json
import math
import uuid
from collections.abc import Mapping
from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.domain.errors import Conflict, InvalidScientificInput
from app.domain.types import Protocol, ProtocolStatus, Provenance, utc_now

REQUIRED_PROTOCOL_FIELDS: Mapping[str, tuple[str, ...]] = {
    "question": (
        "claim_ids",
        "current_evidence",
        "hypothesis",
        "competing_explanation",
        "population",
        "directional_prediction",
    ),
    "design": (
        "intervention",
        "strongest_baseline",
        "simple_control",
        "null_control",
        "ablations",
        "assignment",
        "unit_of_analysis",
    ),
    "data": (
        "artefact_digests",
        "permitted_uses",
        "inclusion_rules",
        "exclusion_rules",
        "split_method",
        "leakage_tests",
        "hidden_test_custodian",
    ),
    "measurement": (
        "primary_endpoint",
        "units",
        "denominator",
        "smallest_useful_effect",
        "secondary_outcomes",
        "tradeoffs",
        "safety_limits",
    ),
    "statistics": (
        "power_rationale",
        "seeds",
        "independent_units",
        "confidence_procedure",
        "missingness",
        "multiple_testing",
        "stopping_policy",
    ),
    "resources": (
        "implementation_digest",
        "image_digest",
        "hardware",
        "model_revision",
        "decoding_settings",
        "time",
        "dollars",
        "storage",
        "retry_ceiling",
    ),
    "reproduction": (
        "environment_instructions",
        "numerical_tolerance",
        "independent_reviewer",
        "minimum_rerun_scope",
    ),
    "ownership": (
        "responsible_investigator",
        "director",
        "evaluator",
        "decision_date",
        "conflict_disclosures",
        "approval_digest",
    ),
}


class ProtocolFieldIssue(BaseModel):
    model_config = ConfigDict(frozen=True)

    group: str
    field: str
    message: str
    severity: Literal["missing", "invalid"] = "missing"


def _missing(value: object) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip()
    if isinstance(value, (tuple, list, dict, set)):
        return len(value) == 0
    return False


def _as_number(value: object) -> int | float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return value


def _semantic_issue(name: str, value: object) -> str | None:
    number = _as_number(value)
    if name == "dollars" and number is not None and number < 0:
        return "dollars must be non-negative"
    if name == "smallest_useful_effect" and number is not None and number <= 0:
        return "smallest useful effect must be positive"
    if name == "retry_ceiling" and number is not None and number < 0:
        return "retry ceiling must be non-negative"
    if name == "numerical_tolerance" and number is not None and number < 0:
        return "numerical tolerance must be non-negative"
    if name == "seeds" and (
        not isinstance(value, (tuple, list))
        or not all(isinstance(v, int) and not isinstance(v, bool) for v in value)
    ):
        return "seeds must be a non-empty list of integers"
    if name == "claim_ids":
        if not isinstance(value, (tuple, list)):
            return "claim_ids must be a list of IDs"
        for item in value:
            try:
                uuid.UUID(str(item))
            except ValueError:
                return "claim_ids must contain valid IDs"
    if name == "decision_date" and isinstance(value, str) and value.strip():
        try:
            date.fromisoformat(value)
        except ValueError:
            return "decision_date must be an ISO date"
    return None


def validate_protocol_fields(fields: Mapping[str, object]) -> tuple[ProtocolFieldIssue, ...]:
    issues: list[ProtocolFieldIssue] = []
    for group, names in REQUIRED_PROTOCOL_FIELDS.items():
        for name in names:
            value = fields.get(name)
            if _missing(value):
                issues.append(
                    ProtocolFieldIssue(
                        group=group, field=name, message="required field is missing"
                    )
                )
                continue
            problem = _semantic_issue(name, value)
            if problem is not None:
                issues.append(
                    ProtocolFieldIssue(
                        group=group,
                        field=name,
                        message=problem,
                        severity="invalid",
                    )
                )
    return tuple(issues)


class ProtocolDraftRequest(BaseModel):
    model_config = ConfigDict(extra="allow")

    candidate_id: uuid.UUID | None = None
    protocol_version: int = Field(default=1, ge=1)

    def fields(self) -> dict[str, object]:
        return dict(self.model_extra or {})


class ProtocolDraft(BaseModel):
    model_config = ConfigDict(frozen=True)

    protocol: Protocol
    validation_issues: tuple[ProtocolFieldIssue, ...] = ()


def _text(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def _seed_tuple(value: object) -> tuple[int, ...]:
    if isinstance(value, (tuple, list)):
        return tuple(v for v in value if isinstance(v, int) and not isinstance(v, bool))
    return ()


def draft_protocol(
    request: ProtocolDraftRequest, *, project_id: uuid.UUID, actor: str
) -> ProtocolDraft:
    fields = request.fields()
    issues = validate_protocol_fields(fields)
    invalid = next((i for i in issues if i.severity == "invalid"), None)
    if invalid is not None:
        raise InvalidScientificInput(
            "protocol_invalid", f"{invalid.field}: {invalid.message}", field=invalid.field
        )

    hypothesis = _text(fields.get("hypothesis"))
    primary_endpoint = _text(fields.get("primary_endpoint"))
    seeds = _seed_tuple(fields.get("seeds"))
    controls = tuple(
        c
        for c in (_text(fields.get("simple_control")), _text(fields.get("null_control")))
        if c
    )
    ablations = fields.get("ablations")
    if isinstance(ablations, (tuple, list)):
        controls += tuple(str(a) for a in ablations if str(a).strip())
    split_method = _text(fields.get("split_method"))
    split_digest = _text(fields.get("split_digest")) or (
        hashlib.sha256(split_method.encode()).hexdigest() if split_method else ""
    )
    analysis_parts = [
        _text(fields.get(name))
        for name in ("analysis_plan", "confidence_procedure", "multiple_testing", "stopping_policy")
        if _text(fields.get(name))
    ]
    analysis_plan = " | ".join(analysis_parts)
    dollars = _as_number(fields.get("dollars"))
    explicit_cap = _as_number(fields.get("cost_cap_usd"))
    cost_cap: float | None = None
    if dollars is not None:
        cost_cap = float(dollars)
    elif explicit_cap is not None:
        cost_cap = float(explicit_cap)

    missing: list[str] = []
    if not hypothesis:
        missing.append("hypothesis")
    if not primary_endpoint:
        missing.append("primary_endpoint")
    if not seeds:
        missing.append("seeds")
    if not controls:
        missing.append("controls")
    if not split_digest:
        missing.append("split_method")
    if not analysis_plan:
        missing.append("analysis_plan")
    if cost_cap is None:
        missing.append("dollars")
    if missing:
        raise InvalidScientificInput(
            "protocol_incomplete",
            "cannot draft a protocol without: " + ", ".join(missing),
            field=missing[0],
        )
    assert cost_cap is not None
    protocol = Protocol(
        project_id=project_id,
        actor=actor,
        provenance=Provenance(source="api.protocols", extractor="protocol-validator-v1"),
        hypothesis=hypothesis,
        protocol_version=request.protocol_version,
        primary_endpoint=primary_endpoint,
        controls=controls,
        split_digest=split_digest,
        seeds=seeds,
        analysis_plan=analysis_plan,
        cost_cap_usd=cost_cap,
        status=ProtocolStatus.DRAFT,
    )
    return ProtocolDraft(protocol=protocol, validation_issues=issues)


class ProtocolRegistrationRequest(BaseModel):
    approval_digest: str | None = None
    authorized_ceiling_usd: float | None = None


class RegistrationPlan(BaseModel):
    model_config = ConfigDict(frozen=True)

    protocol: Protocol
    registered_at: datetime
    idempotent: bool


CONTENT_FIELDS: tuple[str, ...] = (
    "hypothesis",
    "protocol_version",
    "primary_endpoint",
    "controls",
    "split_digest",
    "seeds",
    "analysis_plan",
    "cost_cap_usd",
)


def protocol_content_digest(protocol: Protocol) -> str:
    """Canonical digest of the scientific content the director signs.

    Envelope fields (id, project, revision, timestamps, status) and the
    approval digest itself are excluded so the digest is stable across
    revisions of the same content.
    """
    payload = {name: getattr(protocol, name) for name in CONTENT_FIELDS}
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode()).hexdigest()


def _effective_digest(approval_digest: str, ceiling: float) -> str:
    canonical = json.dumps([approval_digest, ceiling], separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


def plan_registration(
    protocol: Protocol, request: ProtocolRegistrationRequest
) -> RegistrationPlan:
    if not request.approval_digest or not request.approval_digest.strip():
        raise InvalidScientificInput(
            "registration_incomplete", "approval digest is required", field="approval_digest"
        )
    ceiling = request.authorized_ceiling_usd
    if ceiling is None:
        raise InvalidScientificInput(
            "registration_incomplete",
            "authorized ceiling is required",
            field="authorized_ceiling_usd",
        )
    if not math.isfinite(ceiling) or ceiling < 0:
        raise InvalidScientificInput(
            "registration_invalid",
            "authorized ceiling must be a finite non-negative number",
            field="authorized_ceiling_usd",
        )
    effective = _effective_digest(request.approval_digest, ceiling)
    if protocol.status is ProtocolStatus.REGISTERED:
        if protocol.approval_digest == effective:
            return RegistrationPlan(
                protocol=protocol, registered_at=protocol.updated_at, idempotent=True
            )
        raise Conflict(
            "already_registered",
            "protocol is immutable; a different digest cannot re-register it",
            field="approval_digest",
        )
    if protocol.status is ProtocolStatus.SUPERSEDED:
        raise Conflict(
            "invalid_state", "a superseded protocol cannot be registered", field="status"
        )
    expected = protocol_content_digest(protocol)
    if request.approval_digest != expected:
        raise InvalidScientificInput(
            "approval_digest_mismatch",
            "approval digest does not match the protocol contents",
            field="approval_digest",
        )
    registered_at = utc_now()
    updated = protocol.model_copy(
        update={
            "approval_digest": effective,
            "status": ProtocolStatus.REGISTERED,
            "revision": protocol.revision + 1,
            "updated_at": registered_at,
        }
    )
    return RegistrationPlan(protocol=updated, registered_at=registered_at, idempotent=False)


def dump_fields(fields: Mapping[str, Any]) -> dict[str, Any]:
    """Normalise caller fields for logging without leaking binary payloads."""
    return {str(k): v for k, v in fields.items() if isinstance(v, (str, int, float, list, tuple))}
