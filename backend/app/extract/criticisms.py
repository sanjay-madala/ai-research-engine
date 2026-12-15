"""Criticism extraction from public reviews, decisions and meta-reviews.

Spec section 5.1 step 3 and section 5.2: one criticism per issue, speaker
category and target recorded, author replies linked, and a rebuttal treated as
a response only - it never marks an objection resolved. Severity, agreement and
confidence are recorded as separate signals. Persistence keeps the official
rejection rationale verbatim in its own record (with the source speaker type)
and the engine's inference in an ``engine`` record, so neither can overwrite
the other.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Literal, Protocol

from app.domain.types import Criticism, ObjectionCode, ObjectionState, Provenance
from app.extract.model import ModelCaller
from app.extract.taxonomy import map_objection
from app.store.base import Store

SpeakerType = Literal["reviewer", "meta_review", "decision", "author", "curator", "engine"]

EXTRACTOR_VERSION = "criticism-rules/1.0"

_SECTION_HEADING = re.compile(
    r"^\s*(strengths?|weaknesses?|concerns?|limitations?|questions?|summary|decision|meta[- ]?review)"
    r"\s*:?\s*$",
    re.IGNORECASE,
)
_BULLET = re.compile(r"^\s*(?:[-*•]|\(?\d+[.)])\s+(.*)$")
_CRITICISM_CUE = re.compile(
    r"\b(unclear|missing|lacks?|should|concerns?|weak\w*|limited|insufficient|not convincing"
    r"|fails?|questionable|problematic|flawed?|confus\w*|unjustified|overclaim\w*|unresolved"
    r"|wrong|unfair|absent)\b",
    re.IGNORECASE,
)
_SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[A-Z(])")

_SEVERITY_WORDS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (4, ("fatal", "fundamental", "severe", "invalidates")),
    (3, ("major", "significant", "substantial", "serious")),
    (2, ("moderate",)),
    (1, ("minor", "typo", "nit", "small")),
)
_EVIDENCE_LOCATOR = re.compile(r"\b(table|figure|section|eq\.|line)\s*\d", re.IGNORECASE)
_HEDGE = re.compile(r"\b(might|may|possibly|perhaps|seems?|unclear whether)\b", re.IGNORECASE)

_STOPWORDS = frozenset(
    ["the", "a", "an", "and", "or", "of", "to", "in", "on", "for", "with", "by", "is", "are", "was", "were", "be", "been", "this", "that", "it", "its", "as", "at", "from", "we", "our", "their", "they", "not", "no", "only", "can", "could", "should", "would", "may", "might", "more", "than", "into"]
)


class ClaimLike(Protocol):
    id: uuid.UUID
    text: str


@dataclass(frozen=True)
class ClaimRef:
    claim_id: uuid.UUID
    text: str

    @property
    def id(self) -> uuid.UUID:
        return self.claim_id


@dataclass(frozen=True)
class Reply:
    reply_id: uuid.UUID
    text: str = ""
    speaker_type: SpeakerType = "author"


@dataclass(frozen=True)
class FeedbackNote:
    note_id: str
    speaker_type: SpeakerType
    text: str
    replies: tuple[Reply, ...] = ()
    official_rationale: str | None = None


@dataclass(frozen=True)
class EngineInference:
    taxonomy: tuple[ObjectionCode, ...]
    severity: int
    agreement: int
    confidence: int
    method: str = EXTRACTOR_VERSION
    notes: tuple[str, ...] = ()


@dataclass(frozen=True)
class CriticismDraft:
    note_id: str
    source_note: str
    speaker_type: SpeakerType
    issue_text: str
    taxonomy: tuple[ObjectionCode, ...]
    severity: int
    agreement: int
    confidence: int
    claim_ids: tuple[uuid.UUID, ...]
    response_ids: tuple[uuid.UUID, ...]
    current_status: ObjectionState
    official_rationale: str | None
    engine_inference: EngineInference


def _tokens(text: str) -> set[str]:
    return {
        token
        for token in re.findall(r"[a-z0-9][a-z0-9-]+", text.casefold())
        if token not in _STOPWORDS and len(token) > 2
    }


def _jaccard(left: set[str], right: set[str]) -> float:
    if not left or not right:
        return 0.0
    return len(left & right) / len(left | right)


def _sentences(text: str) -> list[str]:
    return [part.strip() for part in _SENTENCE.split(text.strip()) if part.strip()]


def _dedupe(items: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        if item and item not in seen:
            seen.add(item)
            result.append(item)
    return result


_ISSUE_SECTIONS = frozenset(
    {"weakness", "weaknesses", "concern", "concerns", "limitation", "limitations", "question", "questions"}
)
_IGNORED_SECTIONS = frozenset({"strength", "strengths", "summary"})


def extract_issues(note: FeedbackNote) -> list[str]:
    if note.speaker_type == "author":
        return []
    issues: list[str] = []
    section: str | None = None
    for line in note.text.splitlines():
        heading = _SECTION_HEADING.match(line)
        if heading:
            section = heading.group(1).casefold()
            continue
        bullet = _BULLET.match(line)
        if bullet:
            if section in _IGNORED_SECTIONS:
                continue
            issues.append(bullet.group(1).strip())
            continue
        if section in _ISSUE_SECTIONS:
            issues.extend(s for s in _sentences(line) if _CRITICISM_CUE.search(s))
    if not issues:
        issues.extend(s for s in _sentences(note.text) if _CRITICISM_CUE.search(s))
    return _dedupe(issues)


def link_claims(issue_text: str, claims: Sequence[ClaimLike]) -> tuple[uuid.UUID, ...]:
    issue_tokens = _tokens(issue_text)
    matched: list[uuid.UUID] = []
    best: tuple[float, uuid.UUID] | None = None
    for claim in claims:
        if len(claim.text) >= 20 and claim.text in issue_text:
            matched.append(claim.id)
            continue
        score = _jaccard(issue_tokens, _tokens(claim.text))
        if score >= 0.2:
            matched.append(claim.id)
        elif best is None or score > best[0]:
            best = (score, claim.id)
    if not matched and best is not None and best[0] >= 0.12:
        matched.append(best[1])
    return tuple(sorted(set(matched), key=str))


def assess_severity(text: str) -> int:
    folded = text.casefold()
    for level, words in _SEVERITY_WORDS:
        if any(word in folded for word in words):
            return level
    return 2


def assess_confidence(text: str) -> int:
    if _EVIDENCE_LOCATOR.search(text):
        return 4
    if re.search(r"\d", text):
        return 3
    if _HEDGE.search(text):
        return 1
    return 2


def _agreement(draft: CriticismDraft, others: Sequence[CriticismDraft]) -> int:
    speakers = {draft.note_id}
    for other in others:
        if other is draft:
            continue
        if not set(other.taxonomy) & set(draft.taxonomy):
            continue
        if set(other.claim_ids) & set(draft.claim_ids) or _jaccard(
            _tokens(other.issue_text), _tokens(draft.issue_text)
        ) >= 0.3:
            speakers.add(other.note_id)
    return min(len(speakers), 4)


def _rationale_for(note: FeedbackNote) -> str | None:
    if note.official_rationale is not None:
        return note.official_rationale
    if note.speaker_type == "decision":
        return note.text.strip() or None
    return None


async def extract_criticisms(
    notes: Sequence[FeedbackNote],
    claims: Sequence[ClaimLike] = (),
    model: ModelCaller | None = None,
) -> list[CriticismDraft]:
    drafts: list[CriticismDraft] = []
    for note in notes:
        rationale = _rationale_for(note)
        responses = tuple(reply.reply_id for reply in note.replies if reply.speaker_type == "author")
        for position, issue in enumerate(extract_issues(note), start=1):
            taxonomy = await map_objection(issue, model)
            linked = link_claims(issue, claims)
            severity = assess_severity(issue)
            confidence = assess_confidence(issue)
            drafts.append(
                CriticismDraft(
                    note_id=note.note_id,
                    source_note=f"{note.note_id}#issue-{position}",
                    speaker_type=note.speaker_type,
                    issue_text=issue,
                    taxonomy=taxonomy.codes,
                    severity=severity,
                    agreement=1,
                    confidence=confidence,
                    claim_ids=linked,
                    response_ids=responses,
                    current_status=ObjectionState.EXTRACTED,
                    official_rationale=rationale,
                    engine_inference=EngineInference(
                        taxonomy=taxonomy.codes,
                        severity=severity,
                        agreement=1,
                        confidence=confidence,
                        notes=(f"taxonomy-method:{taxonomy.method}",),
                    ),
                )
            )
    assessed = [
        replace(draft, agreement=_agreement(draft, drafts)) for draft in drafts
    ]
    return [
        replace(draft, engine_inference=replace(draft.engine_inference, agreement=draft.agreement))
        for draft in assessed
    ]


def with_curator_codes(
    draft: CriticismDraft, codes: tuple[ObjectionCode, ...]
) -> CriticismDraft:
    """Curator correction changes the current taxonomy, never the official rationale."""
    return replace(draft, taxonomy=tuple(codes))


@dataclass(frozen=True)
class PersistedCriticisms:
    """Records written for a batch of drafts, kept apart by role.

    ``objections`` are the current (possibly curator-corrected) criticisms,
    ``rationales`` hold each note's official rationale verbatim with its source
    speaker type, and ``inferences`` hold the engine's original assessment with
    speaker type ``engine``. A rationale record is never rewritten by later
    inference or correction.
    """

    objections: tuple[Criticism, ...]
    rationales: tuple[Criticism, ...]
    inferences: tuple[Criticism, ...]

    @property
    def all(self) -> tuple[Criticism, ...]:
        return (*self.objections, *self.rationales, *self.inferences)


async def persist_criticisms(
    store: Store,
    *,
    project_id: uuid.UUID,
    drafts: Sequence[CriticismDraft],
    actor: str,
    provenance: Provenance,
) -> PersistedCriticisms:
    objections: list[Criticism] = []
    rationales: list[Criticism] = []
    inferences: list[Criticism] = []
    rationale_notes: set[str] = set()
    for draft in drafts:
        objections.append(
            await store.criticisms.create(
                Criticism(
                    project_id=project_id,
                    actor=actor,
                    provenance=provenance,
                    source_note=draft.source_note,
                    speaker_type=draft.speaker_type,
                    claim_ids=draft.claim_ids,
                    taxonomy=draft.taxonomy,
                    severity=draft.severity,
                    agreement=draft.agreement,
                    confidence=draft.confidence,
                    response_ids=draft.response_ids,
                    current_status=draft.current_status,
                )
            )
        )
        inferences.append(
            await store.criticisms.create(
                Criticism(
                    project_id=project_id,
                    actor=actor,
                    provenance=provenance.model_copy(
                        update={"source": f"{provenance.source}:engine-inference"}
                    ),
                    source_note=f"{draft.source_note}#engine-inference",
                    speaker_type="engine",
                    claim_ids=draft.claim_ids,
                    taxonomy=draft.engine_inference.taxonomy,
                    severity=draft.engine_inference.severity,
                    agreement=draft.engine_inference.agreement,
                    confidence=draft.engine_inference.confidence,
                )
            )
        )
        if draft.official_rationale is not None and draft.note_id not in rationale_notes:
            rationale_notes.add(draft.note_id)
            rationales.append(
                await store.criticisms.create(
                    Criticism(
                        project_id=project_id,
                        actor=actor,
                        provenance=provenance.model_copy(
                            update={"source": f"{provenance.source}:rationale"}
                        ),
                        source_note=draft.official_rationale,
                        speaker_type=draft.speaker_type,
                        claim_ids=(),
                        taxonomy=(),
                        severity=0,
                        agreement=0,
                        confidence=0,
                    )
                )
            )
    return PersistedCriticisms(
        objections=tuple(objections),
        rationales=tuple(rationales),
        inferences=tuple(inferences),
    )
