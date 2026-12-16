from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime

from app.discovery.pipeline import run_pipeline
from app.domain.types import (
    Claim,
    ClaimType,
    Criticism,
    Mechanism,
    Mode,
    MutableRecord,
    ObjectionCode,
    ObjectionState,
    Provenance,
    Snapshot,
    StrategyName,
    Work,
)
from app.store.replay_guard import record_hash

PROJECT = uuid.uuid4()
CUTOFF = datetime(2022, 12, 31, tzinfo=UTC)


def _sealed(*records: MutableRecord) -> Snapshot:
    hashed = {str(r.id): record_hash(r) for r in records}
    return Snapshot(
        project_id=PROJECT,
        actor="fixture",
        provenance=Provenance(source="fixture"),
        mode=Mode.HISTORICAL_REPLAY,
        permitted_record_ids=tuple(uuid.UUID(i) for i in hashed),
        record_hashes=hashed,
        cutoff=CUTOFF,
        policy_version="v1",
        index_version="v1",
        manifest_digest="d" * 64,
        sealed_at=datetime(2023, 1, 1, tzinfo=UTC),
    )


def _claim(**overrides: object) -> Claim:
    base: dict[str, object] = {
        "project_id": PROJECT,
        "actor": "fixture",
        "provenance": Provenance(source="fixture"),
        "created_at": datetime(2021, 6, 1, tzinfo=UTC),
        "version_id": uuid.uuid4(),
        "claim_type": ClaimType.OBSERVATION,
        "text": "source identity reduces stale decisions in long-context agents",
        "population": "agents",
        "intervention": "summary source identity",
        "outcome": "stale_decision_rate",
        "evidence_ids": (uuid.uuid4(), uuid.uuid4()),
    }
    base.update(overrides)
    return Claim(**base)


def _criticism(claim: Claim, **overrides: object) -> Criticism:
    base: dict[str, object] = {
        "project_id": PROJECT,
        "actor": "fixture",
        "provenance": Provenance(source="fixture"),
        "created_at": datetime(2021, 7, 1, tzinfo=UTC),
        "source_note": "review-1",
        "speaker_type": "reviewer",
        "claim_ids": (claim.id,),
        "taxonomy": (ObjectionCode.COST,),
        "severity": 4,
        "agreement": 3,
        "confidence": 3,
        "current_status": ObjectionState.UNRESOLVED,
    }
    base.update(overrides)
    return Criticism(**base)


def _feasibility_tag() -> str:
    return "discovery:changed_feasibility=" + json.dumps(
        {
            "resource": "gpu_hours",
            "original_amount": 400.0,
            "current_amount": 120.0,
            "quality_equivalent": True,
            "remaining_bottleneck": "data licence",
        }
    )


def _scale_tag() -> str:
    return "discovery:scale_dependence=" + json.dumps(
        {"effect": "memory gain", "scales_supported": ["7b"], "planned_sweep_points": 3}
    )


def _work(topic: str, **overrides: object) -> Work:
    base: dict[str, object] = {
        "project_id": PROJECT,
        "actor": "fixture",
        "provenance": Provenance(source="fixture"),
        "created_at": datetime(2021, 5, 1, tzinfo=UTC),
        "canonical_id": f"work-{topic}",
        "topic": topic,
    }
    base.update(overrides)
    return Work(**base)


def _mechanism(**overrides: object) -> Mechanism:
    base: dict[str, object] = {
        "project_id": PROJECT,
        "actor": "fixture",
        "provenance": Provenance(source="fixture"),
        "created_at": datetime(2021, 5, 1, tzinfo=UTC),
        "name": "identity-preserving summary",
        "operation": "keep source identity when compressing context",
        "assumptions": ("summaries preserve provenance",),
    }
    base.update(overrides)
    return Mechanism(**base)


async def _run(records: tuple[object, ...], **overrides: object):
    claims = tuple(r for r in records if isinstance(r, Claim))
    criticisms = tuple(r for r in records if isinstance(r, Criticism))
    mechanisms = tuple(r for r in records if isinstance(r, Mechanism))
    works = tuple(r for r in records if isinstance(r, Work))
    kwargs: dict[str, object] = {
        "project_id": PROJECT,
        "snapshot": _sealed(*records),
        "claims": claims,
        "criticisms": criticisms,
        "mechanisms": mechanisms,
        "works": works,
        "actor": "pipeline",
        "limit": 10,
        "max_cost_usd": 40.0,
    }
    kwargs.update(overrides)
    return await run_pipeline(**kwargs)  # type: ignore[arg-type]


async def test_pipeline_produces_a_ranked_persistable_candidate() -> None:
    claim = _claim(conditions=_feasibility_tag())
    criticism = _criticism(claim)
    work = _work("agents")
    outcome = await _run((claim, criticism, work))
    assert [hit.strategy.value for hit in outcome.hits] == ["changed_feasibility"]
    assert len(outcome.candidates) == 1
    candidate = outcome.candidates[0]
    assert candidate.status.value == "shortlisted"
    assert candidate.band is not None
    assert candidate.abstain_reason is None
    assert candidate.confidence_low is not None
    assert candidate.confidence_high is not None
    assert candidate.source_claim_ids == (claim.id,)
    assert candidate.objection_ids == (criticism.id,)
    assert str(work.id) in {str(w) for w in candidate.nearest_work_ids}


async def test_pipeline_abstains_without_traceable_evidence() -> None:
    claim = _claim(conditions=_feasibility_tag(), evidence_ids=())
    criticism = _criticism(claim)
    outcome = await _run((claim, criticism))
    assert len(outcome.candidates) == 1
    candidate = outcome.candidates[0]
    assert candidate.band is not None
    assert candidate.abstain_reason is not None
    assert "traceable_claims" in candidate.abstain_reason


async def test_pipeline_ignores_resolved_objections() -> None:
    claim = _claim(conditions=_feasibility_tag())
    criticism = _criticism(claim, current_status=ObjectionState.ADDRESSED)
    outcome = await _run((claim, criticism))
    assert outcome.hits == ()
    assert outcome.candidates == ()


async def test_pipeline_requires_structured_facts() -> None:
    claim = _claim()
    criticism = _criticism(claim)
    outcome = await _run((claim, criticism))
    assert outcome.hits == ()
    assert outcome.candidates == ()


async def test_pipeline_executes_only_the_requested_strategies() -> None:
    claim = _claim(conditions=f"{_feasibility_tag()}; {_scale_tag()}")
    criticism = _criticism(claim)
    outcome = await _run(
        (claim, criticism),
        strategies=frozenset({StrategyName.CHANGED_FEASIBILITY}),
    )
    assert [hit.strategy for hit in outcome.hits] == [StrategyName.CHANGED_FEASIBILITY]
    assert outcome.strategies_honoured == (StrategyName.CHANGED_FEASIBILITY,)


async def test_pipeline_without_a_filter_executes_every_signal() -> None:
    claim = _claim(conditions=f"{_feasibility_tag()}; {_scale_tag()}")
    criticism = _criticism(claim)
    outcome = await _run((claim, criticism))
    assert {hit.strategy for hit in outcome.hits} == {
        StrategyName.CHANGED_FEASIBILITY,
        StrategyName.SCALE_DEPENDENCE,
    }
