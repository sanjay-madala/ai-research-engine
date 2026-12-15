"""Claim extraction from parsed documents (spec section 5.1 step 2).

Sentences are classified into the five claim kinds, multi-part claims are
split when each part can be true or false independently, and the fields that
change a claim's meaning (qualifiers, units, sample size, uncertainty,
comparator, evaluation scope) are preserved. Sentence-level context is
inherited by every split part, with part-specific values winning. A field that
is absent stays ``None``: a missing value is never inferred as zero.

Persistence maps the contract fields as follows: ``evaluation_scope``,
``units``, ``sample_size`` and ``qualifiers`` go into ``Claim.conditions`` with
explicit labels, while the claim text keeps the original wording verbatim.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass

from app.domain.types import Claim, ClaimType, EvidenceSpan, Provenance
from app.extract.parser import Paragraph, ParsedDocument, Section, text_digest
from app.store.base import Store

EXTRACTOR_VERSION = "claims-rules/1.0"

_ABBREVIATIONS = (
    "e.g.",
    "i.e.",
    "et al.",
    "fig.",
    "eq.",
    "sec.",
    "tab.",
    "approx.",
    "vs.",
    "cf.",
    "no.",
    "dr.",
    "prof.",
)

_SENTENCE_END = re.compile(r"[.!?](?=\s|$)")
_SEMICOLON = re.compile(r";\s+")
_COORDINATION = re.compile(r",?\s+(?:and|but|while|whereas)\s+")

_ASSUMPTION_CUE = re.compile(r"\b(assum\w*|suppos\w*|let\s+\w+\s+be)\b", re.IGNORECASE)
_METHOD_CUE = re.compile(
    r"\b(we\s+(?:propose|introduce|present|develop|design)|our\s+(?:method|approach|framework|model|algorithm)"
    r"|this\s+paper\s+(?:proposes|introduces))\b",
    re.IGNORECASE,
)
_CONJECTURE_CUE = re.compile(
    r"\b(conjectur\w*|hypothes\w*|we\s+(?:believe|expect|suspect)|may|might|could|likely|presumably|probably)\b",
    re.IGNORECASE,
)
_MATH_CUE = re.compile(
    r"\b(theorem|lemma|corollary|proposition|proof|derivation|bound|inequality|for all|there exists)\b"
    r"|[∀∃≤≥≈∈]|\\frac|\\sum|\\mathbb",
    re.IGNORECASE,
)
_OBSERVATION_CUE = re.compile(
    r"\b(we\s+(?:observe|find|show|measure|report|see)|results?\s+(?:show|indicate|suggest)"
    r"|outperform\w*|improv\w*|reduc\w*|increas\w*|decreas\w*|achiev\w*|drops?|rises?"
    r"|accuracy|error|latency|throughput|score)\b",
    re.IGNORECASE,
)

_BOILERPLATE = re.compile(
    r"^(this paper is organized|the rest of (?:this|the) paper|we thank|in this section"
    r"|figure\s+\d|table\s+\d|see section|the paper is structured)",
    re.IGNORECASE,
)

_UNIT_RE = re.compile(
    r"\d[\d.,]*\s*(percentage points?|pp|%|ms|seconds?|sec|minutes?|hours?|GB|TB|MB|FLOPs?"
    r"|tokens?/[a-z]+|tokens?|[BMK]\s+parameters)",
    re.IGNORECASE,
)
_SAMPLE_SIZE_RES = (
    re.compile(r"\b[nN]\s*=\s*\d+"),
    re.compile(
        r"\b\d+\s+(?:random\s+)?(?:seeds|runs|trials|datasets|tasks|subjects|examples|samples|models|participants)\b",
        re.IGNORECASE,
    ),
    re.compile(r"\bacross\s+\d+\b", re.IGNORECASE),
)
_UNCERTAINTY_RE = re.compile(
    r"(±\s*\d+(?:\.\d+)?|\b\d{2}%\s*(?:CI|confidence interval)[^,;.]*|p\s*[<>=]\s*0?\.\d+"
    r"|std\.?\s*=?\s*\d+(?:\.\d+)?|error bars?)",
    re.IGNORECASE,
)
_COMPARATOR_RE = re.compile(
    r"\b(?:compared\s+(?:to|with)|versus|vs\.?|against|relative\s+to)\s+([^,;.()]+)",
    re.IGNORECASE,
)
_SCOPE_ON_RE = re.compile(r"\bon\s+(?:the\s+)?([A-Z][\w.-]*(?:\s+(?:and\s+)?[A-Z0-9][\w.-]*)*)")
_SCOPE_UNDER_RE = re.compile(r"\bunder\s+([^,;.(]+)")
_SCOPE_REGIME_RE = re.compile(r"\bin\s+the\s+([^,;.]*(?:regime|setting|condition)[^,;.]*)", re.IGNORECASE)
_QUALIFIER_RE = re.compile(
    r"\b(only|up to|at most|at least|approximately|about|roughly|always|never|in most cases|generally|on average)\b",
    re.IGNORECASE,
)
_OUTCOME_RE = re.compile(
    r"\b(accuracy|error rate|error|latency|throughput|loss|F1|precision|recall|perplexity|score|memory|cost|runtime)\b",
    re.IGNORECASE,
)
_INTERVENTION_RE = re.compile(
    r"\b(?:intervention|we\s+(?:apply|use|train with|fine-tune with))\s+([^,;.]+)", re.IGNORECASE
)
_POPULATION_RE = re.compile(
    r"\b(?:population|cohort|participants?|subjects?)\s+(?:of\s+)?([^,;.]+)", re.IGNORECASE
)


def _trimmed(text: str, start: int, end: int) -> tuple[int, int, str] | None:
    chunk = text[start:end]
    stripped = chunk.strip()
    if not stripped:
        return None
    lead = len(chunk) - len(chunk.lstrip())
    return start + lead, start + lead + len(stripped), stripped


def _protected_break(text: str, position: int) -> bool:
    prefix = text[: position + 1].casefold()
    if prefix.endswith(_ABBREVIATIONS):
        return True
    if 0 < position < len(text) - 1 and text[position - 1].isdigit() and text[position + 1].isdigit():
        return True
    following = text[position + 1 :].lstrip()
    return bool(following) and following[0].islower()


def _sentence_spans(text: str) -> list[tuple[int, int, str]]:
    spans: list[tuple[int, int, str]] = []
    start = 0
    for match in _SENTENCE_END.finditer(text):
        if _protected_break(text, match.start()):
            continue
        trimmed = _trimmed(text, start, match.end())
        if trimmed:
            spans.append(trimmed)
        start = match.end()
    trimmed = _trimmed(text, start, len(text))
    if trimmed:
        spans.append(trimmed)
    return spans


def split_sentences(text: str) -> list[str]:
    return [sentence for _, _, sentence in _sentence_spans(text)]


def _classify(sentence: str) -> ClaimType | None:
    if _ASSUMPTION_CUE.search(sentence):
        return ClaimType.ASSUMPTION
    if _METHOD_CUE.search(sentence):
        return ClaimType.PROPOSED_METHOD
    if _CONJECTURE_CUE.search(sentence):
        return ClaimType.CONJECTURE
    if _MATH_CUE.search(sentence):
        return ClaimType.MATHEMATICAL_STATEMENT
    if _OBSERVATION_CUE.search(sentence):
        return ClaimType.OBSERVATION
    return None


def _independent_signal(piece: str) -> bool:
    return bool(
        re.search(r"\d", piece)
        or _OBSERVATION_CUE.search(piece)
        or _METHOD_CUE.search(piece)
        or _ASSUMPTION_CUE.search(piece)
    )


def _split_spans(
    text: str, pattern: re.Pattern[str]
) -> list[tuple[int, int, str]]:
    spans: list[tuple[int, int, str]] = []
    last = 0
    for match in pattern.finditer(text):
        trimmed = _trimmed(text, last, match.start())
        if trimmed:
            spans.append(trimmed)
        last = match.end()
    trimmed = _trimmed(text, last, len(text))
    if trimmed:
        spans.append(trimmed)
    return spans


def split_multi_part(sentence: str, base_offset: int = 0) -> list[tuple[int, int, str]]:
    parts: list[tuple[int, int, str]] = []
    for start, end, chunk in _split_spans(sentence, _SEMICOLON):
        pieces = _split_spans(chunk, _COORDINATION)
        if len(pieces) > 1 and all(_independent_signal(piece) for _, _, piece in pieces):
            parts.extend(
                (base_offset + start + p_start, base_offset + start + p_end, piece)
                for p_start, p_end, piece in pieces
            )
        else:
            parts.append((base_offset + start, base_offset + end, chunk))
    return parts


@dataclass(frozen=True)
class TextLocation:
    version_id: uuid.UUID
    locator: str
    start_offset: int
    end_offset: int
    text_digest: str


@dataclass(frozen=True)
class ClaimFields:
    population: str | None = None
    intervention: str | None = None
    comparator: str | None = None
    outcome: str | None = None
    evaluation_scope: str | None = None
    uncertainty: str | None = None
    units: str | None = None
    sample_size: str | None = None
    qualifiers: tuple[str, ...] = ()

    def merged_with(self, shared: ClaimFields) -> ClaimFields:
        """Part-specific values win; sentence-level context fills the gaps.

        A qualifier, sample size, uncertainty or scope stated once for the whole
        sentence applies to every part split out of it (spec section 5.1 step 2).
        """

        def pick(name: str) -> str | None:
            own: str | None = getattr(self, name)
            inherited: str | None = getattr(shared, name)
            return own if own is not None else inherited

        return ClaimFields(
            population=pick("population"),
            intervention=pick("intervention"),
            comparator=pick("comparator"),
            outcome=pick("outcome"),
            evaluation_scope=pick("evaluation_scope"),
            uncertainty=pick("uncertainty"),
            units=pick("units"),
            sample_size=pick("sample_size"),
            qualifiers=tuple(dict.fromkeys((*self.qualifiers, *shared.qualifiers))),
        )


@dataclass(frozen=True)
class ClaimDraft:
    claim_type: ClaimType
    text: str
    location: TextLocation
    fields: ClaimFields
    in_appendix: bool = False
    confidence: float = 0.8

    def to_claim(
        self,
        *,
        project_id: uuid.UUID,
        actor: str,
        provenance: Provenance,
        evidence_ids: tuple[uuid.UUID, ...] = (),
    ) -> Claim:
        return Claim(
            project_id=project_id,
            actor=actor,
            provenance=provenance,
            version_id=self.location.version_id,
            claim_type=self.claim_type,
            text=self.text,
            population=self.fields.population,
            intervention=self.fields.intervention,
            comparator=self.fields.comparator,
            outcome=self.fields.outcome,
            conditions=_conditions_text(self.fields),
            uncertainty=self.fields.uncertainty,
            evidence_ids=evidence_ids,
        )


def _conditions_text(fields: ClaimFields) -> str | None:
    parts: list[str] = []
    if fields.evaluation_scope:
        parts.append(f"scope: {fields.evaluation_scope}")
    if fields.sample_size:
        parts.append(f"sample: {fields.sample_size}")
    if fields.units:
        parts.append(f"units: {fields.units}")
    if fields.qualifiers:
        parts.append("qualifiers: " + ", ".join(fields.qualifiers))
    return "; ".join(parts) or None


def _first_match(patterns: Sequence[re.Pattern[str]], text: str) -> str | None:
    for pattern in patterns:
        match = pattern.search(text)
        if match:
            return match.group(0).strip()
    return None


def _group1(pattern: re.Pattern[str], text: str) -> str | None:
    match = pattern.search(text)
    return match.group(1).strip().rstrip(".,;:") if match else None


def extract_fields(text: str) -> ClaimFields:
    unit_match = _UNIT_RE.search(text)
    scope = _group1(_SCOPE_ON_RE, text)
    if scope is None:
        scope = _group1(_SCOPE_UNDER_RE, text)
    if scope is None:
        scope = _group1(_SCOPE_REGIME_RE, text)
    return ClaimFields(
        population=_group1(_POPULATION_RE, text),
        intervention=_group1(_INTERVENTION_RE, text),
        comparator=_group1(_COMPARATOR_RE, text),
        outcome=_group1(_OUTCOME_RE, text),
        evaluation_scope=scope,
        uncertainty=_group1(_UNCERTAINTY_RE, text),
        units=unit_match.group(1).strip() if unit_match else None,
        sample_size=_first_match(_SAMPLE_SIZE_RES, text),
        qualifiers=tuple(m.group(0).lower() for m in _QUALIFIER_RE.finditer(text)),
    )


def _claim_drafts(
    document: ParsedDocument, section: Section, paragraph: Paragraph, version_id: uuid.UUID
) -> list[ClaimDraft]:
    drafts: list[ClaimDraft] = []
    locator = document.locator_for(section.index, "paragraph", paragraph.index)
    for sentence_start, _, sentence in _sentence_spans(paragraph.text):
        if _BOILERPLATE.search(sentence):
            continue
        sentence_type = _classify(sentence)
        if sentence_type is None:
            continue
        sentence_fields = extract_fields(sentence)
        for start, end, part in split_multi_part(sentence, base_offset=sentence_start):
            part_type = _classify(part)
            claim_type = part_type or sentence_type
            absolute_start = paragraph.offset.start + start
            absolute_end = paragraph.offset.start + end
            drafts.append(
                ClaimDraft(
                    claim_type=claim_type,
                    text=part,
                    location=TextLocation(
                        version_id=version_id,
                        locator=locator,
                        start_offset=absolute_start,
                        end_offset=absolute_end,
                        text_digest=text_digest(part),
                    ),
                    fields=extract_fields(part).merged_with(sentence_fields),
                    in_appendix=section.is_appendix,
                    confidence=0.9 if part_type else 0.7,
                )
            )
    return drafts


def extract_claims(document: ParsedDocument, version_id: uuid.UUID) -> list[ClaimDraft]:
    """Every claim occurrence is kept: repeats at different offsets are distinct evidence."""
    drafts: list[ClaimDraft] = []
    for section in document.sections:
        for paragraph in section.paragraphs:
            drafts.extend(_claim_drafts(document, section, paragraph, version_id))
    return drafts


async def persist_claims(
    store: Store,
    *,
    project_id: uuid.UUID,
    drafts: Sequence[ClaimDraft],
    artifact_digest: str,
    actor: str,
    provenance: Provenance,
) -> list[Claim]:
    claims: list[Claim] = []
    for draft in drafts:
        span = await store.evidence_spans.create(
            EvidenceSpan(
                project_id=project_id,
                actor=actor,
                provenance=provenance,
                version_id=draft.location.version_id,
                locator=draft.location.locator,
                artifact_digest=artifact_digest,
                start_offset=draft.location.start_offset,
                end_offset=draft.location.end_offset,
                text_digest=draft.location.text_digest,
                extractor=EXTRACTOR_VERSION,
                confidence=draft.confidence,
            )
        )
        claim = draft.to_claim(
            project_id=project_id,
            actor=actor,
            provenance=provenance,
            evidence_ids=(span.id,),
        )
        claims.append(await store.claims.create(claim))
    return claims
