from __future__ import annotations

import uuid

from app.domain.types import ClaimType, Provenance
from app.extract.claims import ClaimDraft, extract_claims, persist_claims, split_sentences
from app.extract.parser import FixtureTextParser, ParsedDocument
from tests.support.memory_store import InMemoryStore

PARAGRAPH = (
    "We observe that the gated model improves accuracy by 2.5 pp on ImageNet "
    "compared to the baseline (n = 5 seeds, ± 0.4). "
    "We assume the inputs are i.i.d. "
    "Theorem 1: for all x, f(x) <= 0. "
    "We conjecture that scaling may help. "
    "We propose a gated encoder that reduces latency by 10 ms; "
    "it also improves throughput by 3 tokens/s. "
    "This paper is organized as follows."
)


def _document(text: str) -> ParsedDocument:
    return FixtureTextParser().parse("v1", text)


def _drafts(text: str = PARAGRAPH) -> list[ClaimDraft]:
    return extract_claims(_document(text), version_id=uuid.uuid4())


def _by_prefix(prefix: str) -> ClaimDraft:
    return next(d for d in _drafts() if d.text.startswith(prefix))


def test_claims_are_separated_by_kind() -> None:
    types = {d.claim_type for d in _drafts()}
    assert ClaimType.OBSERVATION in types
    assert ClaimType.ASSUMPTION in types
    assert ClaimType.MATHEMATICAL_STATEMENT in types
    assert ClaimType.CONJECTURE in types
    assert ClaimType.PROPOSED_METHOD in types


def test_boilerplate_is_not_a_claim() -> None:
    assert not any("organized as follows" in d.text for d in _drafts())


def test_multi_part_claims_are_split_when_truth_varies_independently() -> None:
    parts = [d for d in _drafts() if "latency" in d.text or "throughput" in d.text]
    assert len(parts) == 2
    assert all(";" not in d.text for d in parts)
    assert {d.claim_type for d in parts} == {
        ClaimType.PROPOSED_METHOD,
        ClaimType.OBSERVATION,
    }


def test_coordinated_clause_without_independent_signal_stays_one_claim() -> None:
    drafts = _drafts("We propose a method and evaluate it on three datasets.")
    assert len(drafts) == 1


def test_fields_preserve_units_sample_size_uncertainty_comparator_and_scope() -> None:
    draft = _by_prefix("We observe")
    assert draft.fields.units == "pp"
    assert draft.fields.sample_size is not None
    assert "5" in draft.fields.sample_size
    assert draft.fields.uncertainty is not None
    assert "±" in draft.fields.uncertainty
    assert draft.fields.comparator is not None
    assert "baseline" in draft.fields.comparator
    assert draft.fields.evaluation_scope is not None
    assert "ImageNet" in draft.fields.evaluation_scope


def test_missing_values_stay_missing_never_zero() -> None:
    draft = next(iter(_drafts("Accuracy improves on the test set.")))
    assert draft.fields.units is None
    assert draft.fields.sample_size is None
    assert draft.fields.comparator is None


def test_qualifiers_are_preserved() -> None:
    draft = _by_prefix("We observe")
    assert draft.text.startswith("We observe")
    only_draft = _drafts("Accuracy improves by up to 4% only on small models.")[0]
    assert "up to" in only_draft.fields.qualifiers
    assert "only" in only_draft.fields.qualifiers


def test_offsets_resolve_the_claim_in_the_exact_document_text() -> None:
    document = _document(PARAGRAPH)
    drafts = extract_claims(document, version_id=uuid.uuid4())
    assert drafts
    for draft in drafts:
        assert (
            document.text[draft.location.start_offset : draft.location.end_offset] == draft.text
        )


def test_appendix_claims_carry_the_flag() -> None:
    document = _document("## Appendix A\n\nWe observe an extra 3% gain on held-out data.")
    drafts = extract_claims(document, version_id=uuid.uuid4())
    assert drafts and all(d.in_appendix for d in drafts)


def test_sentence_split_protects_abbreviations_and_decimals() -> None:
    sentences = split_sentences(
        "We use 0.5 of the data, e.g. the first half. Then we stop. Results improve by 1.2 pp."
    )
    assert len(sentences) == 3
    assert sentences[0].endswith("first half.")


async def test_persisted_claims_resolve_to_their_evidence_spans(
    memory_store: InMemoryStore,
) -> None:
    project_id = uuid.uuid4()
    version_id = uuid.uuid4()
    document = _document("We observe that accuracy improves by 3 pp on ImageNet.")
    drafts = extract_claims(document, version_id=version_id)
    claims = await persist_claims(
        memory_store,
        project_id=project_id,
        drafts=drafts,
        artifact_digest=document.digest,
        actor="librarian",
        provenance=Provenance(source="fixture", extractor="fixture-text/1.0"),
    )
    assert len(claims) == 1
    claim = claims[0]
    assert claim.version_id == version_id
    assert len(claim.evidence_ids) == 1
    span = await memory_store.evidence_spans.get(project_id, claim.evidence_ids[0])
    assert span is not None
    assert span.artifact_digest == document.digest
    assert span.locator.startswith("section-")
    assert document.text[span.start_offset : span.end_offset] == claim.text


def test_split_parts_inherit_sentence_level_context() -> None:
    drafts = _drafts(
        "We observe accuracy improves by 2 pp and latency drops by 10 ms "
        "on ImageNet only (n = 5 seeds, ± 0.4)."
    )
    assert len(drafts) == 2
    assert "n = 5" not in drafts[0].text
    for draft in drafts:
        assert draft.fields.sample_size == "n = 5"
        assert draft.fields.uncertainty == "± 0.4"
        assert draft.fields.evaluation_scope == "ImageNet"
        assert "only" in draft.fields.qualifiers


def test_part_specific_fields_win_over_the_sentence_context() -> None:
    drafts = _drafts(
        "We observe accuracy improves by 2 pp on CIFAR and latency drops by 10 ms on ImageNet."
    )
    assert len(drafts) == 2
    assert drafts[0].fields.evaluation_scope == "CIFAR"
    assert drafts[1].fields.evaluation_scope == "ImageNet"


def test_short_claims_are_not_dropped() -> None:
    drafts = _drafts("Accuracy improved 2%.")
    assert len(drafts) == 1
    assert drafts[0].claim_type == ClaimType.OBSERVATION


def test_repeated_claims_keep_their_own_locations() -> None:
    document = _document(
        "# One\n\nAccuracy improves by 3 pp on ImageNet.\n\n"
        "# Two\n\nAccuracy improves by 3 pp on ImageNet."
    )
    drafts = extract_claims(document, version_id=uuid.uuid4())
    assert len(drafts) == 2
    assert len({d.location.start_offset for d in drafts}) == 2
    assert len({d.location.locator for d in drafts}) == 2


async def test_persisted_spans_record_extractor_confidence(
    memory_store: InMemoryStore,
) -> None:
    project_id = uuid.uuid4()
    document = _document("We observe that accuracy improves by 3 pp on ImageNet.")
    drafts = extract_claims(document, version_id=uuid.uuid4())
    claims = await persist_claims(
        memory_store,
        project_id=project_id,
        drafts=drafts,
        artifact_digest=document.digest,
        actor="librarian",
        provenance=Provenance(source="fixture", extractor="fixture-text/1.0"),
    )
    span = await memory_store.evidence_spans.get(project_id, claims[0].evidence_ids[0])
    assert span is not None
    assert span.confidence is not None
    assert 0 < span.confidence <= 1
