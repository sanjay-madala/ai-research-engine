from __future__ import annotations

import uuid

from app.domain.types import ObjectionCode, ObjectionState, Provenance
from app.extract.criticisms import (
    ClaimRef,
    FeedbackNote,
    Reply,
    extract_criticisms,
    extract_issues,
    persist_criticisms,
    with_curator_codes,
)
from tests.support.memory_store import InMemoryStore

REVIEW_TEXT = """Summary: The paper studies gating in encoders.

Strengths:
- The idea is clear and well motivated.

Weaknesses:
- The baseline comparison is missing.
- There are no error bars and only 2 seeds.
- It is unclear how the gate is defined in Table 2.
"""


def _review(note_id: str = "review-1", text: str = REVIEW_TEXT, replies: tuple[Reply, ...] = ()) -> FeedbackNote:
    return FeedbackNote(note_id=note_id, speaker_type="reviewer", text=text, replies=replies)


def test_one_issue_per_weakness_bullet_and_none_from_strengths() -> None:
    issues = extract_issues(_review())
    assert len(issues) == 3
    assert any("baseline" in issue for issue in issues)
    assert any("error bars" in issue for issue in issues)
    assert not any("well motivated" in issue for issue in issues)


async def test_reviewer_decision_and_meta_review_each_speak() -> None:
    notes = [
        _review(),
        FeedbackNote(
            note_id="decision-1",
            speaker_type="decision",
            text="The submission is rejected because the comparison to the strongest baseline is missing.",
        ),
        FeedbackNote(
            note_id="meta-1",
            speaker_type="meta_review",
            text="The concerns about the missing error bars remain.",
        ),
    ]
    drafts = await extract_criticisms(notes)
    speakers = {d.speaker_type for d in drafts}
    assert speakers == {"reviewer", "decision", "meta_review"}
    assert all(d.source_note.startswith(("review-1", "decision-1", "meta-1")) for d in drafts)


async def test_official_rationale_is_preserved_separately_from_engine_inference() -> None:
    rationale = "Rejected: the paper lacks a fair comparison."
    note = FeedbackNote(
        note_id="decision-1",
        speaker_type="decision",
        text=rationale,
        official_rationale=rationale,
    )
    drafts = await extract_criticisms([note])
    assert len(drafts) == 1
    draft = drafts[0]
    assert draft.official_rationale == rationale
    assert draft.engine_inference.taxonomy == draft.taxonomy
    corrected = with_curator_codes(draft, (ObjectionCode.COMM,))
    assert corrected.official_rationale == rationale
    assert corrected.taxonomy == (ObjectionCode.COMM,)
    assert corrected.engine_inference.taxonomy == draft.engine_inference.taxonomy


async def test_author_replies_are_linked_but_never_resolve_the_objection() -> None:
    reply_id = uuid.uuid4()
    note = _review(
        text="Weaknesses:\n- The baseline comparison is missing.\n",
        replies=(Reply(reply_id=reply_id, text="We have added the baseline in the revision."),),
    )
    drafts = await extract_criticisms([note])
    assert len(drafts) == 1
    draft = drafts[0]
    assert draft.response_ids == (reply_id,)
    assert draft.current_status == ObjectionState.EXTRACTED
    assert draft.current_status not in {
        ObjectionState.ADDRESSED,
        ObjectionState.PARTLY_ADDRESSED,
        ObjectionState.ADJUDICATED,
    }


async def test_target_claims_are_recorded() -> None:
    gated = ClaimRef(uuid.uuid4(), "The gated encoder reduces latency on ImageNet.")
    unrelated = ClaimRef(uuid.uuid4(), "Reviewer identities stay pseudonymous in exports.")
    note = _review(text="Weaknesses:\n- The ablation of the gated encoder is missing.\n")
    drafts = await extract_criticisms([note], claims=[gated, unrelated])
    assert drafts[0].claim_ids == (gated.claim_id,)


async def test_severity_agreement_and_confidence_are_separate_signals() -> None:
    notes = [
        _review(
            note_id="review-1",
            text="Weaknesses:\n- The baseline comparison is missing.\n- A fatal flaw in the proof.\n",
        ),
        _review(
            note_id="review-2",
            text="Weaknesses:\n- The baseline comparison is unfair.\n- Minor typo in Table 2.\n",
        ),
    ]
    drafts = await extract_criticisms(notes)
    by_text = {d.issue_text: d for d in drafts}
    fatal = by_text["A fatal flaw in the proof."]
    typo = by_text["Minor typo in Table 2."]
    baseline = [d for d in drafts if "baseline" in d.issue_text]
    assert fatal.severity == 4
    assert typo.severity == 1
    assert typo.confidence == 4
    assert all(d.agreement == 2 for d in baseline)
    assert fatal.agreement == 1


async def test_persisted_criticisms_keep_the_matrix_fields(memory_store: InMemoryStore) -> None:
    project_id = uuid.uuid4()
    drafts = await extract_criticisms([_review()])
    persisted = await persist_criticisms(
        memory_store,
        project_id=project_id,
        drafts=drafts,
        actor="reviewer-pipeline",
        provenance=Provenance(source="fixture-review", extractor="criticism-rules/1.0"),
    )
    assert len(persisted.objections) == 3
    stored = await memory_store.criticisms.get(project_id, persisted.objections[0].id)
    assert stored is not None
    assert stored.taxonomy == persisted.objections[0].taxonomy
    assert stored.severity == persisted.objections[0].severity


async def test_rationale_and_engine_inference_are_persisted_separately(
    memory_store: InMemoryStore,
) -> None:
    project_id = uuid.uuid4()
    rationale = "Rejected: the paper lacks a fair comparison. The writing is unclear."
    note = FeedbackNote(
        note_id="decision-1",
        speaker_type="decision",
        text=rationale,
        official_rationale=rationale,
    )
    drafts = await extract_criticisms([note])
    assert len(drafts) == 2
    corrected = with_curator_codes(drafts[0], (ObjectionCode.COMM,))
    await persist_criticisms(
        memory_store,
        project_id=project_id,
        drafts=[corrected, drafts[1]],
        actor="reviewer-pipeline",
        provenance=Provenance(source="fixture-review"),
    )
    page, _ = await memory_store.criticisms.list(project_id, limit=100)
    rationale_records = [record for record in page if record.source_note == rationale]
    assert len(rationale_records) == 1
    assert rationale_records[0].speaker_type == "decision"
    engine_records = [record for record in page if record.speaker_type == "engine"]
    assert len(engine_records) == 2
    assert {record.taxonomy for record in engine_records} == {
        drafts[0].engine_inference.taxonomy,
        drafts[1].engine_inference.taxonomy,
    }
    objection = next(record for record in page if record.source_note == "decision-1#issue-1")
    assert objection.taxonomy == (ObjectionCode.COMM,)
    assert objection.taxonomy != drafts[0].engine_inference.taxonomy
