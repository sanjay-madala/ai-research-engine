"""End-to-end discovery pipeline over one snapshot (spec sections 7.1-7.4).

Runs strategies -> snapshot retrieval/fusion -> candidate generation -> the
separate skeptic pass -> novelty review -> the priority pipeline, and returns
domain ``Candidate`` records ready to persist.

Structured discovery facts ride on ``Claim.conditions`` entries of the form
``discovery:<strategy>=<json>``. Free text is never parsed into numbers: a
claim without such an entry simply produces no strategy hit. This keeps every
signal an explicit, inspectable input rather than an inferred number.
"""

from __future__ import annotations

import json
import uuid
from datetime import date

from pydantic import BaseModel, ConfigDict, ValidationError

from app.discovery.generation import (
    GeneratedCandidate,
    PriorWorkRef,
    ProposalDraft,
    SkepticReview,
    generate_candidates,
    skeptic_pass,
)
from app.discovery.models import (
    CapabilityPairing,
    DisagreementSignal,
    DiscoverySignals,
    NegativeResultSignal,
    ProofGapBridge,
    ResourceRepricing,
    ScaleEvidence,
    StrategyHit,
    TransferMapping,
)
from app.discovery.novelty import (
    NoveltyLabel,
    NoveltyProposal,
    NoveltyReview,
    PriorWork,
    SearchCoverage,
    review_novelty,
)
from app.discovery.priority import PriorityInput, PriorityResult, prioritize
from app.discovery.retrieval import (
    DEFAULT_RETRIEVERS,
    RetrievalQuery,
    RetrievalResult,
    SnapshotDoc,
    fuse,
)
from app.discovery.screening import RejectionLog
from app.discovery.strategies import STRATEGIES, run_strategies
from app.domain.types import (
    Candidate,
    CandidateStatus,
    Claim,
    Criticism,
    Factor,
    Mechanism,
    ObjectionState,
    Provenance,
    Snapshot,
    StrategyName,
    Work,
    utc_now,
)
from app.shared.scoring import Eligibility

TAG_PREFIX = "discovery:"
RESOLVED_OBJECTION_STATES = frozenset({ObjectionState.ADDRESSED, ObjectionState.UNASSESSABLE})

SIGNAL_MODELS: dict[StrategyName, type[BaseModel]] = {
    StrategyName.CHANGED_FEASIBILITY: ResourceRepricing,
    StrategyName.COMPLEMENTARY_WEAKNESSES: CapabilityPairing,
    StrategyName.DOMAIN_TRANSFER: TransferMapping,
    StrategyName.SCALE_DEPENDENCE: ScaleEvidence,
    StrategyName.THEORETICAL_BRIDGE: ProofGapBridge,
    StrategyName.UNEXPECTED_NEGATIVE_RESULT: NegativeResultSignal,
    StrategyName.DISAGREEMENT_ACROSS_STUDIES: DisagreementSignal,
}

SIGNAL_FIELDS: dict[StrategyName, str] = {
    StrategyName.CHANGED_FEASIBILITY: "repricing",
    StrategyName.COMPLEMENTARY_WEAKNESSES: "capability_pairing",
    StrategyName.DOMAIN_TRANSFER: "transfer",
    StrategyName.SCALE_DEPENDENCE: "scale",
    StrategyName.THEORETICAL_BRIDGE: "proof_bridge",
    StrategyName.UNEXPECTED_NEGATIVE_RESULT: "negative_result",
    StrategyName.DISAGREEMENT_ACROSS_STUDIES: "disagreement",
}

DISTINCT_CONTRIBUTION: dict[NoveltyLabel, int] = {
    NoveltyLabel.ALREADY_ADDRESSED: 0,
    NoveltyLabel.REPLICATION: 1,
    NoveltyLabel.EXTENSION: 2,
    NoveltyLabel.PLAUSIBLE_NEW_COMBINATION: 3,
    NoveltyLabel.UNRESOLVED: 2,
}


class PipelineOutcome(BaseModel):
    model_config = ConfigDict(frozen=True)

    strategies_honoured: tuple[StrategyName, ...] = ()
    hits: tuple[StrategyHit, ...] = ()
    retrieval: tuple[RetrievalResult, ...] = ()
    generated: tuple[GeneratedCandidate, ...] = ()
    skeptics: tuple[SkepticReview, ...] = ()
    novelty: tuple[NoveltyReview, ...] = ()
    priority: PriorityResult | None = None
    candidates: tuple[Candidate, ...] = ()


class _Context(BaseModel):
    model_config = ConfigDict(frozen=True)

    claim: Claim
    criticism: Criticism
    hit: StrategyHit
    signals: DiscoverySignals
    retrieval: RetrievalResult


def parse_signals(
    claim: Claim,
    criticism: Criticism,
    allowed: frozenset[StrategyName] | None = None,
) -> tuple[DiscoverySignals, ...]:
    """Read explicit ``discovery:<strategy>=<json>`` facts from claim conditions."""
    signals: list[DiscoverySignals] = []
    if not claim.conditions:
        return ()
    for entry in claim.conditions.split(";"):
        entry = entry.strip()
        if not entry.startswith(TAG_PREFIX):
            continue
        name, _, payload = entry[len(TAG_PREFIX) :].partition("=")
        try:
            strategy = StrategyName(name.strip())
            if allowed is not None and strategy not in allowed:
                continue
            value = SIGNAL_MODELS[strategy].model_validate(json.loads(payload))
        except (ValueError, ValidationError):
            continue
        signals.append(
            DiscoverySignals(
                claim_ids=(claim.id,),
                objection_codes=criticism.taxonomy,
                mechanism_family=claim.intervention,
                **{SIGNAL_FIELDS[strategy]: value},
            )
        )
    return tuple(signals)


def _snapshot_docs(
    claims: tuple[Claim, ...], mechanisms: tuple[Mechanism, ...], works: tuple[Work, ...]
) -> tuple[SnapshotDoc, ...]:
    docs: list[SnapshotDoc] = [
        SnapshotDoc(
            record_id=claim.id,
            text=claim.text,
            mechanism_family=claim.intervention or "unassigned",
            domain=claim.population or "general",
            claim_ids=(claim.id,),
            evidence_ids=claim.evidence_ids,
            kind="claim",
        )
        for claim in claims
    ]
    docs.extend(
        SnapshotDoc(
            record_id=mechanism.id,
            text=" ".join((mechanism.name, mechanism.operation, *mechanism.assumptions)),
            mechanism_family=mechanism.name,
            domain="mechanism",
            kind="mechanism",
        )
        for mechanism in mechanisms
    )
    docs.extend(
        SnapshotDoc(
            record_id=work.id,
            text=" ".join((work.canonical_id, work.topic or "")),
            mechanism_family=str(work.family_id or work.canonical_id),
            domain=work.topic or "general",
            kind="work",
        )
        for work in works
    )
    return tuple(docs)


def _draft(context: _Context) -> ProposalDraft:
    claim = context.claim
    nearest = context.retrieval.selected[:3]
    evidence = list(claim.evidence_ids)
    for doc in nearest:
        evidence.extend(doc.evidence_ids)
    endpoint = claim.outcome or "primary_metric"
    if nearest:
        intervention = (
            f"apply {nearest[0].mechanism_family} to: {claim.text[:160]}"
        )
        alternative = (
            f"the effect may come from {nearest[0].mechanism_family} alone rather than "
            "the proposed combination"
        )
    else:
        intervention = f"re-test under a stricter control: {claim.text[:160]}"
        alternative = "the effect may come from the length of the intervention alone"
    return ProposalDraft(
        draft_id=f"{context.hit.strategy.value}:{claim.id}",
        claim_ids=context.hit.claim_ids,
        objection_ids=(context.criticism.id,),
        strategy=context.hit.strategy,
        mechanism_family=context.signals.mechanism_family or "unassigned",
        regime=claim.population or "general",
        endpoint=endpoint,
        intervention=intervention,
        alternative_explanation=alternative,
        prediction=f"{endpoint} improves beyond a length-matched baseline",
        failure_condition=f"no difference on {endpoint} against a length-matched control",
        minimal_experiment=f"compare against a length-matched control on {claim.population or 'the same'} cases",
        evidence_ids=tuple(dict.fromkeys(evidence)),
    )


def _prior_refs(context: _Context, draft: ProposalDraft) -> tuple[PriorWorkRef, ...]:
    return tuple(
        PriorWorkRef(
            work_id=str(doc.record_id),
            title=doc.text[:80],
            task=doc.domain,
            equivalent=(
                doc.kind == "work"
                and doc.mechanism_family == draft.mechanism_family
                and doc.domain == draft.regime
            ),
        )
        for doc in context.retrieval.selected
    )


def _novelty(
    context: _Context, draft: ProposalDraft, search_date: date
) -> NoveltyReview:
    prior_works = tuple(
        PriorWork(
            work_id=str(doc.record_id),
            title=doc.text[:80],
            mechanism=doc.mechanism_family,
            task=doc.domain,
        )
        for doc in context.retrieval.selected
        if doc.kind != "claim"
    )
    inspected = len(prior_works)
    return review_novelty(
        NoveltyProposal(mechanism=draft.mechanism_family, regime=draft.regime, endpoint=draft.endpoint),
        prior_works,
        SearchCoverage(
            searched_sources=tuple(r.channel for r in DEFAULT_RETRIEVERS),
            closest_works_inspected=inspected,
            closest_works_available=inspected,
            search_date=search_date,
        ),
    )


def _priority_input(
    candidate: GeneratedCandidate,
    context: _Context,
    novelty: NoveltyReview,
    snapshot: Snapshot,
    project_id: uuid.UUID,
    actor: str,
    max_cost_usd: float,
    limit: int,
) -> PriorityInput:
    draft = candidate.draft
    claim = context.claim
    ratings: dict[Factor, int | None] = {
        Factor.IMPORTANCE: context.criticism.severity,
        Factor.EVIDENCE_QUALITY: min(4, len(claim.evidence_ids)),
        Factor.ENABLING_CHANGE: 4 if context.hit.shortlistable() else 2,
        Factor.DISTINCT_CONTRIBUTION: DISTINCT_CONTRIBUTION[novelty.label],
        Factor.DISCRIMINATING_POWER: (
            3 if draft.alternative_explanation and draft.failure_condition else 1
        ),
        Factor.FEASIBILITY: 3 if draft.minimal_experiment else 1,
        Factor.REPRODUCIBILITY: 3 if "control" in draft.minimal_experiment else 1,
    }
    eligibility = Eligibility(
        traceable_claims=bool(claim.evidence_ids),
        remaining_objection=True,
        feasible_measurement=bool(draft.endpoint) and bool(claim.outcome),
        applicable_permissions=snapshot.sealed_at is not None,
        allowed_scope=True,
        cost_estimate=max_cost_usd > 0,
        equivalent_prior_work=novelty.closes_candidate,
        deliberate_replication=novelty.label is NoveltyLabel.REPLICATION,
    )
    nearest_work_ids = tuple(
        doc.record_id for doc in context.retrieval.selected if doc.kind == "work"
    )[:3]
    record = Candidate(
        id=uuid.uuid5(uuid.NAMESPACE_URL, f"{project_id}:{draft.draft_id}"),
        project_id=project_id,
        actor=actor,
        provenance=Provenance(source="discovery.pipeline", extractor="pipeline-v1"),
        snapshot_id=snapshot.id,
        strategy=draft.strategy,
        source_claim_ids=draft.claim_ids,
        objection_ids=draft.objection_ids,
        proposed_change=draft.intervention,
        counterargument=draft.alternative_explanation,
        prediction=draft.prediction,
        failure_condition=draft.failure_condition,
        primary_metric=draft.endpoint,
        nearest_work_ids=nearest_work_ids,
        score_factors=ratings,
        status=CandidateStatus.SCREENED,
    )
    return PriorityInput(
        candidate=record,
        mechanism_family=draft.mechanism_family,
        eligibility=eligibility,
        disputed=(
            frozenset({Factor.DISTINCT_CONTRIBUTION})
            if novelty.label is NoveltyLabel.UNRESOLVED
            else frozenset()
        ),
        cost_usd=round(max_cost_usd / max(1, limit), 6),
    )


def _status_for(candidate_id: str, priority: PriorityResult) -> CandidateStatus:
    if candidate_id in {r.candidate_id for r in priority.ranked}:
        return CandidateStatus.SHORTLISTED
    if candidate_id in {r.candidate_id for r in priority.unconstrained}:
        return CandidateStatus.SCREENED
    if candidate_id in {d.candidate_id for d in priority.suppressed}:
        return CandidateStatus.ALREADY_ADDRESSED
    return CandidateStatus.DEFERRED


async def run_pipeline(
    *,
    project_id: uuid.UUID,
    snapshot: Snapshot,
    claims: tuple[Claim, ...],
    criticisms: tuple[Criticism, ...],
    mechanisms: tuple[Mechanism, ...] = (),
    works: tuple[Work, ...] = (),
    actor: str = "discovery-pipeline",
    limit: int = 10,
    max_cost_usd: float = 0.0,
    strategies: frozenset[StrategyName] | None = None,
) -> PipelineOutcome:
    honoured = tuple(
        strategy.name
        for strategy in STRATEGIES
        if strategies is None or strategy.name in strategies
    )
    claims_by_id = {claim.id: claim for claim in claims}
    docs = _snapshot_docs(claims, mechanisms, works)
    search_date = snapshot.cutoff.date() if snapshot.cutoff else utc_now().date()
    hits: list[StrategyHit] = []
    contexts: list[_Context] = []
    for criticism in criticisms:
        if criticism.current_status in RESOLVED_OBJECTION_STATES:
            continue
        for claim_id in criticism.claim_ids:
            claim = claims_by_id.get(claim_id)
            if claim is None:
                continue
            for signals in parse_signals(claim, criticism, strategies):
                for hit in run_strategies(signals):
                    if not hit.shortlistable():
                        continue
                    retrieval = fuse(
                        RetrievalQuery(
                            text=f"{hit.rationale} {claim.text}",
                            domain=claim.population or "general",
                        ),
                        docs,
                    )
                    hits.append(hit)
                    contexts.append(
                        _Context(
                            claim=claim,
                            criticism=criticism,
                            hit=hit,
                            signals=signals,
                            retrieval=retrieval,
                        )
                    )
    drafts = tuple(_draft(context) for context in contexts)
    generation = generate_candidates(drafts, rejection_log=RejectionLog())
    by_draft = {context.hit.strategy.value + ":" + str(context.claim.id): context for context in contexts}
    generated: list[GeneratedCandidate] = []
    skeptics: list[SkepticReview] = []
    novelty_reviews: list[NoveltyReview] = []
    priority_inputs: list[PriorityInput] = []
    for candidate in generation.candidates:
        context = by_draft[candidate.draft.draft_id]
        skeptics.append(skeptic_pass(candidate, _prior_refs(context, candidate.draft)))
        review = _novelty(context, candidate.draft, search_date)
        novelty_reviews.append(review)
        priority_inputs.append(
            _priority_input(
                candidate, context, review, snapshot, project_id, actor, max_cost_usd, limit
            )
        )
        generated.append(candidate)
    priority = (
        prioritize(tuple(priority_inputs), limit=limit) if priority_inputs else None
    )
    persisted: list[Candidate] = []
    if priority is not None:
        for annotated in priority.candidates:
            status = _status_for(str(annotated.id), priority)
            persisted.append(annotated.model_copy(update={"status": status}))
    return PipelineOutcome(
        strategies_honoured=honoured,
        hits=tuple(hits),
        retrieval=tuple(context.retrieval for context in contexts),
        generated=tuple(generated),
        skeptics=tuple(skeptics),
        novelty=tuple(novelty_reviews),
        priority=priority,
        candidates=tuple(persisted),
    )
