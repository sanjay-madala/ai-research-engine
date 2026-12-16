"""Real Hugging Face seed importer (spec sections 4.1 IN-01, 4.2, 5.1 and 5.2; rulings R20-R22).

Reads the public seed files ``manifest.jsonl`` and ``dataset.jsonl`` from
Vidushee/iclr-rejected-papers-with-code-1k, cross-checks the two files, and maps
each verified row into the frozen record contracts:

- one ``Work`` per forum (``canonical_id = forum``);
- one ``Version`` (source ``hf_seed_real``, revision ``seed``, digest = sha256 of
  the row's canonical JSON) and one ``Submission`` (ICLR, year, decision
  verbatim, ``PEER_REVIEWED_REJECTION`` only when the status says rejected,
  label source ``DATASET_REPORTED``);
- the review text retained as a document artefact, with one ``EvidenceSpan``
  per non-empty review field whose locator, offsets and text digest resolve
  against that retained text;
- one ``Criticism`` per review (speaker type ``reviewer``) and one for a
  non-empty meta-review (speaker type ``meta_review``). Every criticism links
  the spans of the review text it was derived from. The importer never marks
  anything resolved: a review that raises concerns is ``UNRESOLVED``.
- the abstract retained as its own artefact; claim extraction runs over it with
  the deterministic rules extractor (no network model is involved).

Taxonomy mapping (spec 5.2; ruling R22). The classified text is the
concatenation of ``weaknesses``, ``questions`` and ``summary`` in that order
(the review body ``review_text`` when all three are empty), matched
case-insensitively with word-boundary patterns. ``BASE`` is the default when
non-empty text matches nothing; ``OTHER`` is returned for empty or
low-information text. Several codes may apply to one review.

| Code | Phrases / patterns |
|---|---|
| BASE | baseline, comparator, compare/comparison, matched resources/compute/tuning, tuning, state-of-the-art, SOTA |
| ABL | ablation, which part/component/module, attribution, sensitivity analysis/test |
| STAT | variance, statistical/significance, confidence interval, error bar, confounding, leakage, random/multiple/different seeds, sample size, p-value, standard deviation, repeated runs/trials |
| SCALE | scale/scaling/scalability, larger/smaller model, model size, number of parameters |
| GEN | generalization, external validity, only one/single dataset/domain/task, other/different domains, cross-domain, transfer(ability), robustness |
| THEORY | proof, theorem, lemma, proposition, derivation, theoretical analysis/guarantee/result, formal proof/analysis, assumption, upper/lower/error/worst-case bound, convergence proof/rate, counterexample, mathematically, correctness |
| COST | latency, runtime, wall-clock, throughput, computational/compute/memory/storage/communication/training/inference/query/time/energy/GPU/CPU cost, cost-effective, expensive, GPU-hours, FLOPs, memory usage/footprint, energy consumption, computational/memory/training/inference/query/energy/cost efficiency, efficiency gain, too slow |
| NOV | novelty, prior work, incremental, not new, similar to/ideas/approach, limited novelty/contribution, marginal/minor contribution/improvement, difference from prior work |
| COMM | unclear, clarity, presentation, confusing, typo, ambiguous, poorly written, definition, notation, grammar, formatting, readability, organization |
| DATA | dataset, benchmark, label noise, data quality, contamination, annotation, class imbalance |
| INTEGRITY | integrity, fabrication, plagiarism, cannot reproduce, suspicious, ethics/ethical, misconduct, reproducibility |
| OTHER | no pattern: empty or low-information text (pointers, placeholders) |

A presentation or typo complaint yields ``THEORY`` only when it also names a
genuine theory problem (wrong/incorrect/missing proof, invalid assumption);
resource remarks yield ``COST`` only through cost/latency/resource patterns
("at the cost of accuracy" and "cost function" do not match).

Numeric mapping (documented, missing value -> 0):

- rating -> severity: ``<=2 -> 4``, ``<=4 -> 3``, ``<=6 -> 2``, ``<=8 -> 1``,
  ``>=9 -> 0``;
- confidence -> agreement and confidence: ``1..5 -> 0..4`` (``score - 1``).
  The seed records no separate agreement field, so the reviewer's stated
  certainty stands for both the strength of their assent and the certainty of
  the assessment.

Low-information flag: a review whose objection text (weaknesses + questions,
falling back to the review body) is empty or only pointers/placeholders ("see
weaknesses", "please refer to the weaknesses", "None", "See above.") still
becomes one Criticism, flagged with taxonomy ``OTHER`` (its summary may describe
the paper, but it states no objection) and severity, agreement and confidence
all 0, so it never inflates the ranking weight. Its evidence span covers
whatever retained text exists, or a retained "(no review text)" marker for a
completely empty review.

Meta-reviews have no numeric fields, so they reuse the extract slice's text
heuristics (severity/confidence) and are counted as one agreeing speaker.

Every row is imported through the store's project-scoped ``run_once`` keyed by
``real-seed:<forum>``, so a second import replays instead of duplicating
records. Exclusions carry a reason and are counted in the JSON report.
"""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from functools import partial
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from app.domain.seed import RealSeedRow, SeedReview
from app.domain.types import (
    Claim,
    Criticism,
    DecisionCategory,
    DecisionLabelSource,
    EvidenceSpan,
    ObjectionCode,
    ObjectionState,
    Provenance,
    SourceVersionState,
    Submission,
    Version,
    Work,
)
from app.extract.claims import extract_claims, persist_claims
from app.extract.criticisms import assess_confidence, assess_severity, link_claims
from app.extract.parser import FixtureTextParser, text_digest
from app.shared.idempotency import IdempotencyRecord, canonical_request_digest
from app.store.base import Store

IMPORTER_VERSION = "real-seed/1.0"
SOURCE_NAME = "hf_seed_real"
SOURCE_REVISION = "seed"
VENUE = "ICLR"
ACTOR = "seed-importer"
KNOWN_YEARS = frozenset(range(2018, 2027))
TEXT_FIELDS: tuple[str, ...] = ("summary", "strengths", "weaknesses", "questions", "review_text")

_RECORD_COUNTERS: tuple[str, ...] = (
    "works",
    "versions",
    "submissions",
    "evidence_spans",
    "claims",
    "criticisms",
)

_REQUIRED_TOP_LEVEL_TEXT: tuple[str, ...] = (
    "title",
    "status",
    "abstract",
    "decision",
    "meta_review",
)
_OPTIONAL_TOP_LEVEL_TEXT: tuple[str, ...] = (
    "arxiv_id",
    "openreview_url",
    "paper_pdf",
    "paper_pdf_sha256",
    "code_repository",
    "code_url",
    "code_commit",
    "code_archive",
    "code_archive_sha256",
    "authors_source",
)
_REVIEW_STRING_FIELDS: tuple[str, ...] = tuple(
    name for name in SeedReview.model_fields if name != "tcdate"
)

NO_REVIEW_TEXT = "(no review text)"

TAXONOMY_PATTERNS: Mapping[ObjectionCode, tuple[str, ...]] = {
    ObjectionCode.BASE: (
        r"\bbaselines?\b",
        r"\bcomparators?\b",
        r"\bcompar(?:e|es|ed|ing|ison|isons)\b",
        r"\bmatched (?:resources|compute|tuning|hyperparameters|budget)\b",
        r"\btuning\b",
        r"\bstate[- ]of[- ]the[- ]art\b",
        r"\bsota\b",
    ),
    ObjectionCode.ABL: (
        r"\bablation(?:s)?\b",
        r"\bwhich (?:part|component|module)\b",
        r"\battribut(?:e|ed|ion)\b",
        r"\bsensitivity (?:analysis|test)\b",
    ),
    ObjectionCode.STAT: (
        r"\bvariance\b",
        r"\bstatistical(?:ly)?\b",
        r"\bsignificance\b",
        r"\bconfidence intervals?\b",
        r"\berror bars?\b",
        r"\bconfound(?:s|ed|ing)?\b",
        r"\bleakage\b",
        r"\brandom seeds?\b",
        r"\bmultiple seeds?\b",
        r"\bdifferent seeds?\b",
        r"\bsample sizes?\b",
        r"\bp[- ]values?\b",
        r"\bstandard deviations?\b",
        r"\brepeated (?:runs|trials|experiments)\b",
    ),
    ObjectionCode.SCALE: (
        r"\bscal(?:e|es|ing|ability)\b",
        r"\blarger models?\b",
        r"\bsmaller models?\b",
        r"\bmodel sizes?\b",
        r"\bnumber of parameters\b",
    ),
    ObjectionCode.GEN: (
        r"\bgenerali[sz](?:e|es|ed|ation|ability)\b",
        r"\bexternal validity\b",
        r"\bonly (?:one|a single|single) (?:dataset|domain|task|benchmark|model)\b",
        r"\bsingle dataset\b",
        r"\bother domains?\b",
        r"\bdifferent domains?\b",
        r"\bcross[- ]domain\b",
        r"\btransfer(?:ability)?\b",
        r"\brobustness\b",
    ),
    ObjectionCode.THEORY: (
        r"\bproofs?\b",
        r"\btheorems?\b",
        r"\blemma(?:s)?\b",
        r"\bpropositions?\b",
        r"\bderivations?\b",
        r"\btheoretical (?:analysis|guarantee|guarantees|result|results|justification|claim|claims|framework)\b",
        r"\bformal (?:proof|analysis|guarantee|derivation|treatment)\b",
        r"\bassumptions?\b",
        r"\b(?:upper|lower|error|worst[- ]case) bounds?\b",
        r"\bconvergence (?:proof|rate|guarantee|analysis)\b",
        r"\bcounterexamples?\b",
        r"\bmathematical(?:ly)?\b",
        r"\bcorrectness\b",
    ),
    ObjectionCode.COST: (
        r"\blatency\b",
        r"\bruntime\b",
        r"\bwall[- ]clock\b",
        r"\bthroughput\b",
        (
            r"\b(?:computational|compute|memory|storage|communication|training|inference"
            r"|query|time|energy|gpu|cpu|monetary|financial) costs?\b"
        ),
        r"\bcost[- ]effective\b",
        r"\bexpensive\b",
        r"\bgpu[- ]hours?\b",
        r"\bflops?\b",
        r"\bmemory (?:usage|footprint|consumption|cost)\b",
        r"\benergy (?:consumption|cost|savings)\b",
        r"\b(?:computational|compute|memory|training|inference|query|energy|cost) efficiency\b",
        r"\befficiency gains?\b",
        r"\btoo slow\b",
    ),
    ObjectionCode.NOV: (
        r"\bnovelty\b",
        r"\bprior work\b",
        r"\bincremental\b",
        r"\bnot (?:sufficiently )?new\b",
        r"\bsimilar (?:to|ideas?|approach(?:es)?)\b",
        r"\blimited (?:novelty|contribution)\b",
        r"\b(?:marginal|minor) (?:contribution|improvement)\b",
        r"\bdifference (?:from|to) prior\b",
    ),
    ObjectionCode.COMM: (
        r"\bunclear\b",
        r"\bclarity\b",
        r"\bpresentation\b",
        r"\bconfusing\b",
        r"\btypos?\b",
        r"\bambiguous\b",
        r"\bpoorly written\b",
        r"\bdefinitions?\b",
        r"\bnotation(?:al)?\b",
        r"\bgrammar\b",
        r"\bgrammatical\b",
        r"\bformatting\b",
        r"\breadab(?:le|ility)\b",
        r"\borganization\b",
    ),
    ObjectionCode.DATA: (
        r"\bdatasets?\b",
        r"\bbenchmarks?\b",
        r"\blabel noise\b",
        r"\bdata quality\b",
        r"\bcontamination\b",
        r"\bannotations?\b",
        r"\bclass imbalance\b",
    ),
    ObjectionCode.INTEGRITY: (
        r"\bintegrity\b",
        r"\bfabricat",
        r"\bplagiar",
        r"\bcannot (?:be )?reproduc",
        r"\bsuspicious\b",
        r"\bethic(?:s|al)\b",
        r"\bmisconduct\b",
        r"\breproducib(?:le|ility)\b",
    ),
}
_COMPILED_TAXONOMY: Mapping[ObjectionCode, tuple[re.Pattern[str], ...]] = {
    code: tuple(re.compile(pattern, re.IGNORECASE) for pattern in patterns)
    for code, patterns in TAXONOMY_PATTERNS.items()
}

_PRESENTATION_CUE = re.compile(
    r"\b(?:typos?|grammar|grammatical|formatting|notation|notational|presentation"
    r"|clarity|unclear|confusing|readability|readable|well[- ]written|poorly written"
    r"|writing)\b",
    re.IGNORECASE,
)
_THEORY_PROBLEM = re.compile(
    r"\b(?:wrong|incorrect|missing|unproven|false|flawed|invalid|unjustified|questionable"
    r"|does not hold|not correct)\b",
    re.IGNORECASE,
)
_POINTER_LINE = re.compile(
    r"^(?:please\s+)?(?:see|refer(?:\s+to)?|check(?:\s+out)?|look\s+at|read)\s+(?:the\s+)?"
    r"(?:weakness(?:es)?|questions?|below|above|paper|details?|sections?|reviews?)[.!]?$",
    re.IGNORECASE,
)
_PLACEHOLDER_LINE = re.compile(r"^(?:n/?a|none|nothing|no comments?|[-–—?.!]+)$", re.IGNORECASE)

_REVIEW_SPAN_FIELDS: tuple[str, ...] = (
    "weaknesses",
    "questions",
    "summary",
    "review_text",
    "strengths",
)


class SeedCorpusError(ValueError):
    """The seed files themselves are unreadable or malformed."""


class ExclusionReason(StrEnum):
    MANIFEST_MISSING = "manifest_missing"
    MANIFEST_MISMATCH = "manifest_mismatch"
    DUPLICATE_FORUM = "duplicate_forum"
    EMPTY_TITLE = "empty_title"
    UNKNOWN_YEAR = "unknown_year"
    INVALID_ROW = "invalid_row"
    MISSING_REVIEW = "missing_review"
    REVIEW_COUNT_MISMATCH = "review_count_mismatch"
    HASH_MISMATCH = "hash_mismatch"


class SpanResolutionError(ValueError):
    """An evidence span does not resolve against its retained text."""


def _file_digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for number, line in enumerate(path.read_text().split("\n"), start=1):
        if not line.strip():
            continue
        try:
            value = json.loads(line)
        except json.JSONDecodeError as exc:
            raise SeedCorpusError(f"{path.name}:{number}: invalid JSON: {exc}") from exc
        if not isinstance(value, dict):
            raise SeedCorpusError(f"{path.name}:{number}: row is not a JSON object")
        rows.append(value)
    return rows


def _as_text(value: object) -> str | None:
    """Normalize a seed field to the string type the frozen row model declares.

    The upstream files store numbers as bare numbers in some years and as
    "score: rationale" strings in others, signatures as lists and the review
    container as a nested object. None of that changes the information, so it
    is flattened here instead of requesting a contract change.
    """
    if value is None:
        return None
    if isinstance(value, str):
        return value
    if isinstance(value, Mapping):
        return json.dumps(value, sort_keys=True)
    if isinstance(value, (list, tuple)):
        return ", ".join(str(item) for item in value)
    return str(value)


def _normalize_review(raw: Mapping[str, Any]) -> dict[str, Any]:
    data = dict(raw)
    for name in _REVIEW_STRING_FIELDS:
        if name in data:
            data[name] = _as_text(data[name])
    return data


def _normalize_row(raw: Mapping[str, Any]) -> dict[str, Any]:
    data = dict(raw)
    for name in _REQUIRED_TOP_LEVEL_TEXT:
        data[name] = _as_text(raw.get(name)) or ""
    for name in _OPTIONAL_TOP_LEVEL_TEXT:
        if name in data:
            data[name] = _as_text(data[name])
    reviews = raw.get("reviews")
    data["reviews"] = (
        [_normalize_review(item) for item in reviews] if isinstance(reviews, list) else []
    )
    return data


def _validation_detail(exc: ValidationError) -> str:
    errors = exc.errors()
    if not errors:
        return str(exc)
    first = errors[0]
    return f"{'.'.join(str(part) for part in first.get('loc', ()))}: {first.get('msg', '')}"


@dataclass(frozen=True)
class CorpusEntry:
    """One dataset row after the cross-file checks, imported or excluded."""

    forum: str
    position: int
    raw: Mapping[str, Any] | None
    row: RealSeedRow | None
    manifest_row: RealSeedRow | None
    exclusion: ExclusionReason | None = None
    detail: str = ""

    @property
    def digest(self) -> str:
        if self.raw is None:
            raise SeedCorpusError(f"row {self.forum} has no dataset payload")
        return canonical_request_digest(self.raw)


class RealSeedCorpus:
    """Reads and validates ``manifest.jsonl`` and ``dataset.jsonl`` from a seed directory.

    The dataset file is the intake: every dataset row becomes exactly one
    ``CorpusEntry``, either included or excluded with a reason. Manifest rows
    are cross-checked by forum, title and year. Referenced PDF/code files are
    optional: when the file exists on disk its recorded sha256 is verified
    before use, a mismatch excludes the row (R20), and a file without a
    recorded hash is never used.
    """

    def __init__(self, seed_dir: Path) -> None:
        self._seed_dir = Path(seed_dir)

    @property
    def seed_dir(self) -> Path:
        return self._seed_dir

    @property
    def manifest_digest(self) -> str:
        return _file_digest(self._seed_dir / "manifest.jsonl")

    @property
    def dataset_digest(self) -> str:
        return _file_digest(self._seed_dir / "dataset.jsonl")

    def load(self) -> list[CorpusEntry]:
        manifest_raw = _read_jsonl(self._seed_dir / "manifest.jsonl")
        dataset_raw = _read_jsonl(self._seed_dir / "dataset.jsonl")

        manifest_rows: dict[str, RealSeedRow] = {}
        manifest_errors: dict[str, str] = {}
        for raw in manifest_raw:
            forum = str(raw.get("forum") or "")
            try:
                manifest_rows[forum] = RealSeedRow.model_validate(_normalize_row(raw))
            except ValidationError as exc:
                manifest_errors[forum] = _validation_detail(exc)

        entries: list[CorpusEntry] = []
        seen: set[str] = set()
        for position, raw in enumerate(dataset_raw):
            forum = str(raw.get("forum") or f"dataset-row-{position}")
            entries.append(
                self._entry(position, forum, raw, manifest_rows, manifest_errors, seen)
            )
        return entries

    def _entry(
        self,
        position: int,
        forum: str,
        raw: Mapping[str, Any],
        manifest_rows: Mapping[str, RealSeedRow],
        manifest_errors: Mapping[str, str],
        seen: set[str],
    ) -> CorpusEntry:
        def excluded(reason: ExclusionReason, detail: str = "") -> CorpusEntry:
            return CorpusEntry(
                forum=forum,
                position=position,
                raw=raw,
                row=None,
                manifest_row=manifest_rows.get(forum),
                exclusion=reason,
                detail=detail,
            )

        if forum in seen:
            return excluded(ExclusionReason.DUPLICATE_FORUM, "forum already imported from an earlier row")
        seen.add(forum)

        if not str(raw.get("title") or "").strip():
            return excluded(ExclusionReason.EMPTY_TITLE)
        year = raw.get("year")
        if not isinstance(year, int) or year not in KNOWN_YEARS:
            return excluded(ExclusionReason.UNKNOWN_YEAR, f"year={year!r}")

        try:
            row = RealSeedRow.model_validate(_normalize_row(raw))
        except ValidationError as exc:
            return excluded(ExclusionReason.INVALID_ROW, _validation_detail(exc))

        manifest_row = manifest_rows.get(forum)
        if manifest_row is None:
            if forum in manifest_errors:
                return excluded(ExclusionReason.INVALID_ROW, f"manifest: {manifest_errors[forum]}")
            return excluded(ExclusionReason.MANIFEST_MISSING)
        if manifest_row.title != row.title or manifest_row.year != row.year:
            return excluded(
                ExclusionReason.MANIFEST_MISMATCH,
                f"{forum}: manifest title/year {manifest_row.title!r}/{manifest_row.year} !="
                f" dataset {row.title!r}/{row.year}",
            )
        if not row.reviews:
            return excluded(ExclusionReason.MISSING_REVIEW)
        if not row.review_count_matches:
            return excluded(
                ExclusionReason.REVIEW_COUNT_MISMATCH,
                f"num_reviews={row.num_reviews} but {len(row.reviews)} review records",
            )
        hash_problem = self._hash_problem(row)
        if hash_problem is not None:
            return excluded(ExclusionReason.HASH_MISMATCH, hash_problem)
        return CorpusEntry(
            forum=forum,
            position=position,
            raw=raw,
            row=row,
            manifest_row=manifest_row,
        )

    def _hash_problem(self, row: RealSeedRow) -> str | None:
        for relative, expected in (
            (row.paper_pdf, row.paper_pdf_sha256),
            (row.code_archive, row.code_archive_sha256),
        ):
            if not relative or not expected:
                continue
            path = self._seed_dir / relative
            if not path.is_file():
                continue
            actual = _file_digest(path)
            if actual != expected:
                return f"{relative}: sha256 {actual} != recorded {expected}"
        return None


@dataclass(frozen=True)
class RetainedBlock:
    locator: str
    text: str
    start: int
    end: int


@dataclass(frozen=True)
class RetainedDocument:
    text: str
    blocks: tuple[RetainedBlock, ...]


def _render_review_document(row: RealSeedRow) -> RetainedDocument:
    """One retained markdown document per row; every span offset points into it."""
    parts: list[str] = []
    blocks: list[RetainedBlock] = []
    offset = 0

    def add(locator: str, text: str) -> None:
        nonlocal offset
        if not text.strip():
            return
        heading = f"## {locator}\n"
        parts.append(heading)
        offset += len(heading)
        start = offset
        parts.append(text)
        offset += len(text)
        parts.append("\n\n")
        offset += 2
        blocks.append(RetainedBlock(locator=locator, text=text, start=start, end=start + len(text)))

    add("meta-review", row.meta_review)
    for review in row.reviews:
        wrote_text = False
        for field_name in TEXT_FIELDS:
            text = getattr(review, field_name) or ""
            if text.strip():
                wrote_text = True
            add(f"review/{review.id}/{field_name}", text)
        if not wrote_text:
            add(f"review/{review.id}/empty", NO_REVIEW_TEXT)
    return RetainedDocument(text="".join(parts), blocks=tuple(blocks))


def resolve_span(document: str, span: EvidenceSpan) -> str:
    """Return the span's text, proving the offsets and digest resolve.

    Raises ``SpanResolutionError`` when the span points outside the retained
    text or the text digest does not match what is stored there.
    """
    if span.start_offset is None or span.end_offset is None:
        raise SpanResolutionError(f"{span.locator}: span has no offsets")
    start, end = span.start_offset, span.end_offset
    if not 0 <= start <= end <= len(document):
        raise SpanResolutionError(
            f"{span.locator}: offsets {start}:{end} outside retained text of length {len(document)}"
        )
    text = document[start:end]
    if text_digest(text) != span.text_digest:
        raise SpanResolutionError(f"{span.locator}: text digest does not match the retained text")
    return text


def _leading_int(value: str | None) -> int | None:
    if not value:
        return None
    match = re.match(r"\s*(\d+)", value)
    return int(match.group(1)) if match else None


_RATING_SEVERITY: tuple[tuple[int, int], ...] = ((2, 4), (4, 3), (6, 2), (8, 1))


def severity_from_rating(rating: str | None) -> int:
    parsed = _leading_int(rating)
    if parsed is None:
        return 0
    for ceiling, severity in _RATING_SEVERITY:
        if parsed <= ceiling:
            return severity
    return 0


def confidence_from_confidence(confidence: str | None) -> int:
    parsed = _leading_int(confidence)
    if parsed is None:
        return 0
    return max(0, min(4, parsed - 1))


def agreement_from_confidence(confidence: str | None) -> int:
    """Agreement from the confidence score: the seed has no agreement field."""
    return confidence_from_confidence(confidence)


def _is_filler(text: str) -> bool:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return bool(lines) and all(
        _POINTER_LINE.match(line) or _PLACEHOLDER_LINE.match(line) for line in lines
    )


def is_low_information(text: str) -> bool:
    """True when the text is empty or only pointers/placeholders."""
    stripped = text.strip()
    return not stripped or _is_filler(stripped)


def review_issue_text(review: SeedReview) -> str:
    """The objection-bearing text: weaknesses + questions, else the review body."""
    text = "\n".join(
        part for part in (review.weaknesses, review.questions) if part and part.strip()
    )
    if is_low_information(text) and (review.review_text or "").strip():
        text = review.review_text or ""
    return text


def taxonomy_text(review: SeedReview) -> str:
    """The text the taxonomy is assigned from: weaknesses, questions, summary, in order."""
    text = "\n".join(
        part
        for part in (review.weaknesses, review.questions, review.summary)
        if part and part.strip()
    )
    if is_low_information(text) and (review.review_text or "").strip():
        text = review.review_text or ""
    return text


def taxonomy_for(text: str) -> tuple[ObjectionCode, ...]:
    if is_low_information(text):
        return (ObjectionCode.OTHER,)
    codes = tuple(
        code
        for code, patterns in _COMPILED_TAXONOMY.items()
        if any(pattern.search(text) for pattern in patterns)
    )
    if (
        ObjectionCode.THEORY in codes
        and _PRESENTATION_CUE.search(text)
        and not _THEORY_PROBLEM.search(text)
    ):
        codes = tuple(code for code in codes if code is not ObjectionCode.THEORY)
    return codes or (ObjectionCode.BASE,)


def taxonomy_for_review(review: SeedReview) -> tuple[ObjectionCode, ...]:
    """One review's taxonomy; a low-information objection is flagged ``OTHER``."""
    if is_low_information(review_issue_text(review)):
        return (ObjectionCode.OTHER,)
    return taxonomy_for(taxonomy_text(review))


@dataclass
class _ClaimHandle:
    """Adapter for ``link_claims``: its protocol declares settable attributes."""

    id: uuid.UUID
    text: str


def _review_span_locators(review: SeedReview) -> tuple[str, ...]:
    locators = tuple(
        f"review/{review.id}/{field_name}"
        for field_name in _REVIEW_SPAN_FIELDS
        if (getattr(review, field_name) or "").strip()
    )
    return locators or (f"review/{review.id}/empty",)


@dataclass(frozen=True)
class ExcludedRow:
    forum: str
    reason: ExclusionReason
    detail: str = ""


@dataclass(frozen=True)
class ImportReport:
    """Counts of one import run plus the exclusions report."""

    seed_dir: str
    manifest_digest: str
    dataset_digest: str
    rows_read: int
    imported: int
    replayed: int
    excluded: int
    exclusions: dict[str, int]
    excluded_rows: tuple[ExcludedRow, ...]
    by_year: dict[int, int]
    works: int
    versions: int
    submissions: int
    evidence_spans: int
    claims: int
    criticisms: int

    @property
    def records(self) -> dict[str, int]:
        return {
            "works": self.works,
            "versions": self.versions,
            "submissions": self.submissions,
            "evidence_spans": self.evidence_spans,
            "claims": self.claims,
            "criticisms": self.criticisms,
        }

    def to_json(self) -> dict[str, object]:
        return {
            "seed_dir": self.seed_dir,
            "manifest_digest": self.manifest_digest,
            "dataset_digest": self.dataset_digest,
            "rows_read": self.rows_read,
            "imported": self.imported,
            "replayed": self.replayed,
            "excluded": self.excluded,
            "exclusions": dict(self.exclusions),
            "excluded_rows": [
                {"forum": row.forum, "reason": row.reason.value, "detail": row.detail}
                for row in self.excluded_rows
            ],
            "by_year": {str(year): count for year, count in sorted(self.by_year.items())},
            "records": self.records,
        }


class RealSeedImporter:
    """Maps verified seed rows into the store, idempotently per forum."""

    def __init__(self, store: Store, *, project_id: uuid.UUID, actor: str = ACTOR) -> None:
        self._store = store
        self._project_id = project_id
        self._actor = actor
        self._provenance = Provenance(
            source=SOURCE_NAME,
            source_version=SOURCE_REVISION,
            extractor=IMPORTER_VERSION,
        )

    async def import_corpus(self, corpus: RealSeedCorpus) -> ImportReport:
        entries = corpus.load()
        exclusion_counts: Counter[ExclusionReason] = Counter()
        excluded_rows: list[ExcludedRow] = []
        imported = replayed = 0
        totals: Counter[str] = Counter()
        by_year: Counter[int] = Counter()

        for entry in entries:
            if entry.exclusion is not None or entry.row is None:
                reason = entry.exclusion or ExclusionReason.INVALID_ROW
                exclusion_counts[reason] += 1
                excluded_rows.append(
                    ExcludedRow(forum=entry.forum, reason=reason, detail=entry.detail)
                )
                continue
            by_year[entry.row.year] += 1
            key = f"real-seed:{entry.forum}"
            existing = await self._store.idempotency.get(self._project_id, key)
            record = IdempotencyRecord(
                project_id=self._project_id,
                key=key,
                request_digest=entry.digest,
                response={},
            )
            response = await self._store.idempotency.run_once(
                record, partial(self._import_entry, entry)
            )
            if existing is not None:
                replayed += 1
                continue
            imported += 1
            for name in _RECORD_COUNTERS:
                value = response.get(name, 0)
                totals[name] += value if isinstance(value, int) else 0

        exclusions = {reason.value: exclusion_counts.get(reason, 0) for reason in ExclusionReason}
        return ImportReport(
            seed_dir=str(corpus.seed_dir),
            manifest_digest=corpus.manifest_digest,
            dataset_digest=corpus.dataset_digest,
            rows_read=len(entries),
            imported=imported,
            replayed=replayed,
            excluded=len(excluded_rows),
            exclusions=exclusions,
            excluded_rows=tuple(excluded_rows),
            by_year=dict(by_year),
            works=totals["works"],
            versions=totals["versions"],
            submissions=totals["submissions"],
            evidence_spans=totals["evidence_spans"],
            claims=totals["claims"],
            criticisms=totals["criticisms"],
        )

    async def _import_entry(self, entry: CorpusEntry) -> dict[str, object]:
        row = entry.row
        if row is None:
            raise SeedCorpusError(f"row {entry.forum} is excluded and cannot be imported")

        work = await self._store.works.create(
            Work(
                project_id=self._project_id,
                actor=self._actor,
                provenance=self._provenance,
                canonical_id=row.forum,
                aliases=(row.arxiv_id,) if row.arxiv_id else (),
                public_attribution=", ".join(row.authors) or None,
            )
        )
        version = await self._store.versions.create(
            Version(
                project_id=self._project_id,
                actor=self._actor,
                provenance=self._provenance,
                work_id=work.id,
                source=SOURCE_NAME,
                external_id=row.forum,
                source_revision=SOURCE_REVISION,
                digest=entry.digest,
                state=SourceVersionState.VERIFIED,
            )
        )
        submission = await self._store.submissions.create(
            Submission(
                project_id=self._project_id,
                actor=self._actor,
                provenance=self._provenance,
                version_id=version.id,
                venue=VENUE,
                year=row.year,
                forum=row.forum,
                original_decision=row.decision,
                normalized_decision=(
                    DecisionCategory.PEER_REVIEWED_REJECTION
                    if row.is_rejected
                    else DecisionCategory.UNKNOWN
                ),
                label_source=DecisionLabelSource.DATASET_REPORTED,
                decision_available=bool(row.decision.strip()),
            )
        )

        retained = _render_review_document(row)
        retained_ref = await self._store.artifacts.put(
            retained.text.encode("utf-8"), "text/markdown"
        )
        spans: dict[str, EvidenceSpan] = {}
        for block in retained.blocks:
            spans[block.locator] = await self._store.evidence_spans.create(
                self._span(version.id, retained_ref.digest, block)
            )

        claims = await self._abstract_claims(row, version.id)
        criticisms = await self._criticisms(row, spans, claims)

        return {
            "works": 1,
            "versions": 1,
            "submissions": 1,
            "evidence_spans": len(spans) + len(claims),
            "claims": len(claims),
            "criticisms": len(criticisms),
            "work_id": str(work.id),
            "version_id": str(version.id),
            "submission_id": str(submission.id),
        }

    def _span(self, version_id: uuid.UUID, artifact_digest: str, block: RetainedBlock) -> EvidenceSpan:
        return EvidenceSpan(
            project_id=self._project_id,
            actor=self._actor,
            provenance=self._provenance,
            version_id=version_id,
            locator=block.locator,
            artifact_digest=artifact_digest,
            start_offset=block.start,
            end_offset=block.end,
            text_digest=text_digest(block.text),
            extractor=IMPORTER_VERSION,
            confidence=1.0,
        )

    async def _abstract_claims(self, row: RealSeedRow, version_id: uuid.UUID) -> tuple[Claim, ...]:
        if not row.abstract.strip():
            return ()
        abstract_ref = await self._store.artifacts.put(row.abstract.encode("utf-8"), "text/plain")
        document = FixtureTextParser().parse(str(version_id), row.abstract, "text/plain")
        drafts = extract_claims(document, version_id)
        persisted = await persist_claims(
            self._store,
            project_id=self._project_id,
            drafts=drafts,
            artifact_digest=abstract_ref.digest,
            actor=self._actor,
            provenance=self._provenance,
        )
        return tuple(persisted)

    async def _criticisms(
        self,
        row: RealSeedRow,
        spans: Mapping[str, EvidenceSpan],
        claims: Sequence[Claim],
    ) -> tuple[Criticism, ...]:
        claim_refs = tuple(_ClaimHandle(claim.id, claim.text) for claim in claims)
        criticisms: list[Criticism] = []
        for review in row.reviews:
            issue_text = review_issue_text(review)
            low_information = is_low_information(issue_text)
            evidence_ids = tuple(
                spans[locator].id
                for locator in _review_span_locators(review)
                if locator in spans
            )
            criticisms.append(
                await self._store.criticisms.create(
                    Criticism(
                        project_id=self._project_id,
                        actor=self._actor,
                        provenance=self._provenance,
                        source_note=f"hf-seed:{row.forum}:review:{review.id}",
                        speaker_type="reviewer",
                        claim_ids=link_claims(issue_text, claim_refs),
                        taxonomy=taxonomy_for_review(review),
                        severity=0 if low_information else severity_from_rating(review.rating),
                        agreement=(
                            0 if low_information else agreement_from_confidence(review.confidence)
                        ),
                        confidence=(
                            0 if low_information else confidence_from_confidence(review.confidence)
                        ),
                        current_status=(
                            ObjectionState.EXTRACTED
                            if low_information
                            else ObjectionState.UNRESOLVED
                        ),
                        evidence_ids=evidence_ids,
                    )
                )
            )

        if row.meta_review.strip():
            meta_span = spans.get("meta-review")
            low_information = is_low_information(row.meta_review)
            criticisms.append(
                await self._store.criticisms.create(
                    Criticism(
                        project_id=self._project_id,
                        actor=self._actor,
                        provenance=self._provenance,
                        source_note=f"hf-seed:{row.forum}:meta-review",
                        speaker_type="meta_review",
                        claim_ids=link_claims(row.meta_review, claim_refs),
                        taxonomy=taxonomy_for(row.meta_review),
                        severity=0 if low_information else assess_severity(row.meta_review),
                        agreement=0 if low_information else 1,
                        confidence=0 if low_information else assess_confidence(row.meta_review),
                        current_status=ObjectionState.UNRESOLVED,
                        evidence_ids=(meta_span.id,) if meta_span is not None else (),
                    )
                )
            )
        return tuple(criticisms)
