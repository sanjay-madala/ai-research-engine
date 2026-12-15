from __future__ import annotations

import uuid

import pytest

from app.discovery.protocols import (
    REQUIRED_PROTOCOL_FIELDS,
    ProtocolDraftRequest,
    draft_protocol,
    validate_protocol_fields,
)
from app.domain.errors import InvalidScientificInput
from app.domain.types import ProtocolStatus

PROJECT = uuid.uuid4()


def _complete_fields() -> dict[str, object]:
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


def test_complete_fields_produce_no_issues() -> None:
    issues = validate_protocol_fields(_complete_fields())
    assert issues == ()


@pytest.mark.parametrize("group", sorted(REQUIRED_PROTOCOL_FIELDS))
def test_each_group_reports_its_missing_fields(group: str) -> None:
    fields = _complete_fields()
    for name in REQUIRED_PROTOCOL_FIELDS[group]:
        del fields[name]
    issues = validate_protocol_fields(fields)
    reported = {(i.group, i.field) for i in issues}
    for name in REQUIRED_PROTOCOL_FIELDS[group]:
        assert (group, name) in reported


def test_blank_string_counts_as_missing() -> None:
    fields = _complete_fields()
    fields["primary_endpoint"] = "   "
    issues = validate_protocol_fields(fields)
    assert any(i.field == "primary_endpoint" for i in issues)


def test_negative_dollars_is_invalid() -> None:
    fields = _complete_fields()
    fields["dollars"] = -1
    issues = validate_protocol_fields(fields)
    assert any(i.field == "dollars" and i.severity == "invalid" for i in issues)


def test_smallest_useful_effect_must_be_positive() -> None:
    fields = _complete_fields()
    fields["smallest_useful_effect"] = 0
    assert any(i.field == "smallest_useful_effect" for i in validate_protocol_fields(fields))


def test_seeds_must_be_non_empty_ints() -> None:
    fields = _complete_fields()
    fields["seeds"] = []
    assert any(i.field == "seeds" for i in validate_protocol_fields(fields))
    fields["seeds"] = ["not-an-int"]
    assert any(i.field == "seeds" for i in validate_protocol_fields(fields))


def test_draft_protocol_derives_core_record_from_fields() -> None:
    request = ProtocolDraftRequest(**_complete_fields())
    draft = draft_protocol(request, project_id=PROJECT, actor="scientist-1")
    assert draft.protocol.status is ProtocolStatus.DRAFT
    assert draft.protocol.hypothesis == "hypothesis-value"
    assert draft.protocol.primary_endpoint == "primary_endpoint-value"
    assert draft.protocol.seeds == (11, 23)
    assert draft.protocol.cost_cap_usd == 120.0
    assert draft.validation_issues == ()


def test_draft_protocol_reports_remaining_field_issues() -> None:
    fields = _complete_fields()
    del fields["independent_reviewer"]
    del fields["population"]
    draft = draft_protocol(ProtocolDraftRequest(**fields), project_id=PROJECT, actor="scientist-1")
    assert {i.field for i in draft.validation_issues} == {"independent_reviewer", "population"}


def test_draft_protocol_rejects_when_core_fields_missing() -> None:
    fields = _complete_fields()
    del fields["hypothesis"]
    del fields["seeds"]
    with pytest.raises(InvalidScientificInput) as excinfo:
        draft_protocol(ProtocolDraftRequest(**fields), project_id=PROJECT, actor="scientist-1")
    assert excinfo.value.field == "hypothesis"
    assert "seeds" in excinfo.value.message


def test_draft_protocol_rejects_invalid_values() -> None:
    fields = _complete_fields()
    fields["dollars"] = -3
    with pytest.raises(InvalidScientificInput) as excinfo:
        draft_protocol(ProtocolDraftRequest(**fields), project_id=PROJECT, actor="scientist-1")
    assert excinfo.value.field == "dollars"
