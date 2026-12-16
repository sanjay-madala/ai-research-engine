"""Analysis workspace over exported artefacts (slice A1; api-contract.md, R23).

The workspace reads a directory of exported analysis artefacts - ``report.json``
and ``dossier-<rank>-<forum>.md`` files - into an in-memory index built once at
construction. Search is case-insensitive token matching: a document token
matches a query token when it equals it or starts with it, and a dossier is a
hit only when every query token matches somewhere in its title or body.
``year`` and ``code`` are exact filters, results are rank-ordered with the last
rank as the cursor, and facets count the filtered set.

QA reuses the workspace packer and the model gateway instead of duplicating
long-context logic (R23): evidence is selected by search score, packed within
the request's caps, and - only when a model key and a gateway are configured -
answered through the gateway inside a ledger reservation for ``max_cost_usd``,
with the answer's cited ranks verified against the evidence actually sent.
Without a key the answer is never fabricated: the result is ``evidence_only``
with ``reason="model_gateway_unavailable"``.
"""

from __future__ import annotations

import json
import os
import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from app.domain.errors import InvalidScientificInput, NotFound
from app.domain.types import LedgerEntry, ObjectionCode, Provenance
from app.store.base import Ledger
from app.workspace.base import (
    EvidenceItem,
    ModelGateway,
    ModelRegistration,
    PackingLimits,
    RegisteredTokenizer,
    TaskRequest,
    UnknownReference,
    Usage,
    verify_references,
)
from app.workspace.gateway import API_KEY_ENV, OpenAICompatibleGateway
from app.workspace.packing import ContextPacker
from app.workspace.tokens import CharRatioCounter

ANALYSIS_DIR_ENV = "SL_ANALYSIS_DIR"
DEFAULT_ANALYSIS_DIR = Path("../scratch/analysis-all")
MODEL_KEY_ENV = API_KEY_ENV

_DOSSIER_FILE = re.compile(r"^dossier-(\d+)-(.+)\.md$")
_RANK_TITLE = re.compile(r"^#\s+(\d+)\.\s+(.+?)\s*$")
_HEADER_FIELD = re.compile(r"^-\s+([A-Za-z][A-Za-z ]*?):\s*(.*?)\s*$")
_OBJECTION_HEADING = re.compile(r"^###\s+\d+\.\s+(.+?)\s*$")
_TOKEN = re.compile(r"[a-z0-9]+")
_OBJECTIONS_SECTION = "## Objections"
_OBJECTION_CODES = frozenset(member.value for member in ObjectionCode)

SNIPPET_LENGTH = 240
QA_EXCERPT_LIMIT = 1200
QA_PROMPT_VERSION = "analysis-qa-v1"
QA_MODEL_NAME = "analysis-qa"
QA_MODEL_POLICY = "analysis-qa"
QA_MAX_OUTPUT_TOKENS = 4096
QA_TEMPERATURE = 1.0
QA_USABLE_INPUT_TOKENS = 120_000
EVIDENCE_ONLY_REASON = "model_gateway_unavailable"
NO_EVIDENCE_REASON = "no_matching_evidence"
NO_CONTEXT_REASON = "no_evidence_within_context_limit"

QA_RESPONSE_SCHEMA: dict[str, object] = {
    "type": "object",
    "properties": {
        "answer": {"type": "string"},
        "citations": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["answer"],
    "additionalProperties": False,
}


def analysis_dir_from_env() -> Path:
    """The analysis artefact directory: ``SL_ANALYSIS_DIR`` or the contract default."""
    return Path(os.environ.get(ANALYSIS_DIR_ENV, str(DEFAULT_ANALYSIS_DIR)))


def _tokens(text: str) -> tuple[str, ...]:
    return tuple(_TOKEN.findall(text.lower()))


def _distinct(tokens: Sequence[str]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(tokens))


def _int_or(value: str, default: int) -> int:
    try:
        return int(value)
    except ValueError:
        return default


def _float_or(value: str, default: float) -> float:
    try:
        return float(value)
    except ValueError:
        return default


@dataclass(frozen=True)
class Dossier:
    """One exported dossier: header fields parsed, full Markdown retained."""

    rank: int
    forum: str
    title: str
    year: int
    weight: float
    codes: tuple[str, ...]
    markdown: str
    filename: str


def parse_dossier(markdown: str, filename: str) -> Dossier | None:
    """Parse a ``dossier-<rank>-<forum>.md`` export, or None for another file.

    Header fields come from the ``- key: value`` block under the H1; objection
    codes come from the ``### <n>. CODE, ...`` headings inside ``## Objections``
    and are kept only when they are taxonomy values. The filename is the
    fallback for rank, forum and title, so a hand-trimmed dossier still loads.
    """
    name = _DOSSIER_FILE.match(filename)
    if name is None:
        return None
    rank = int(name.group(1))
    forum = name.group(2)
    title = ""
    year = 0
    weight = 0.0
    codes: list[str] = []
    in_objections = False
    for line in markdown.splitlines():
        stripped = line.strip()
        if stripped.startswith("## "):
            in_objections = stripped == _OBJECTIONS_SECTION
            continue
        if not title:
            heading = _RANK_TITLE.match(stripped)
            if heading is not None:
                title = heading.group(2)
                continue
        if in_objections:
            objection = _OBJECTION_HEADING.match(stripped)
            if objection is not None:
                for raw in objection.group(1).split(","):
                    code = raw.strip().upper()
                    if code in _OBJECTION_CODES and code not in codes:
                        codes.append(code)
            continue
        field_match = _HEADER_FIELD.match(stripped)
        if field_match is None:
            continue
        key, value = field_match.group(1).strip().lower(), field_match.group(2)
        if key == "forum" and value:
            forum = value
        elif key == "year":
            year = _int_or(value, year)
        elif key == "weight":
            weight = _float_or(value, weight)
    return Dossier(
        rank=rank,
        forum=forum,
        title=title or forum,
        year=year,
        weight=weight,
        codes=tuple(codes),
        markdown=markdown,
        filename=filename,
    )


@dataclass(frozen=True)
class DossierMatch:
    dossier: Dossier
    snippet: str


@dataclass(frozen=True)
class DossierPage:
    items: tuple[DossierMatch, ...]
    next_cursor: str | None
    years: dict[int, int]
    codes: dict[str, int]


@dataclass(frozen=True)
class QAEvidence:
    rank: int
    forum: str
    title: str
    excerpt: str


@dataclass(frozen=True)
class QAResult:
    status: Literal["answered", "evidence_only"]
    answer: str | None
    reason: str | None
    evidence: tuple[QAEvidence, ...]
    usage: Usage | None


def _excerpt(text: str, tokens: Sequence[str], limit: int) -> str:
    """A window of ``text`` centred on the first query match, bounded by ``limit``."""
    if len(text) <= limit:
        return text
    lowered = text.lower()
    positions = [found for token in tokens if (found := lowered.find(token)) >= 0]
    start = max(0, min(positions) - limit // 4) if positions else 0
    end = min(len(text), start + limit)
    start = max(0, end - limit)
    prefix = "…" if start > 0 else ""
    suffix = "…" if end < len(text) else ""
    return prefix + text[start:end] + suffix


class AnalysisWorkspace:
    """In-memory index over one exported analysis directory."""

    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self._report: Any = self._load_report()
        by_rank: dict[int, Dossier] = {}
        if self.root.is_dir():
            for path in sorted(self.root.glob("dossier-*.md")):
                dossier = parse_dossier(path.read_text(encoding="utf-8"), path.name)
                if dossier is not None and dossier.rank not in by_rank:
                    by_rank[dossier.rank] = dossier
        self._by_rank = by_rank
        self._dossiers = tuple(by_rank[rank] for rank in sorted(by_rank))
        self._text = {
            dossier.rank: f"{dossier.title}\n{dossier.markdown}".lower()
            for dossier in self._dossiers
        }
        self._token_set = {
            dossier.rank: frozenset(_tokens(self._text[dossier.rank]))
            for dossier in self._dossiers
        }
        self._title_tokens = {
            dossier.rank: frozenset(_tokens(dossier.title)) for dossier in self._dossiers
        }

    def _load_report(self) -> Any:
        path = self.root / "report.json"
        if not path.is_file():
            return None
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise InvalidScientificInput(
                "invalid_analysis_report",
                f"report.json is not readable JSON: {exc}",
                field="report",
            ) from exc

    def report(self) -> Any:
        """The exported report.json content."""
        if self._report is None:
            raise NotFound("analysis report", "report.json")
        return self._report

    def dossiers(self) -> tuple[Dossier, ...]:
        return self._dossiers

    def get(self, rank: int) -> Dossier | None:
        return self._by_rank.get(rank)

    def _token_matches(self, rank: int, token: str) -> bool:
        return any(candidate.startswith(token) for candidate in self._token_set[rank])

    def _score(self, rank: int, query_tokens: Sequence[str]) -> float:
        """Search score: a title match counts 3, a body match 1, per distinct token."""
        score = 0.0
        for token in query_tokens:
            if any(candidate.startswith(token) for candidate in self._title_tokens[rank]):
                score += 3.0
            elif self._token_matches(rank, token):
                score += 1.0
        return score

    def _filtered(
        self, query: str | None, year: int | None, code: str | None
    ) -> list[Dossier]:
        query_tokens = _distinct(_tokens(query or ""))
        normalized_code = code.strip().upper() if code and code.strip() else None
        return [
            dossier
            for dossier in self._dossiers
            if all(self._token_matches(dossier.rank, token) for token in query_tokens)
            and (year is None or dossier.year == year)
            and (normalized_code is None or normalized_code in dossier.codes)
        ]

    def _snippet(self, dossier: Dossier, tokens: Sequence[str]) -> str:
        _, _, body = dossier.markdown.partition("\n")
        text = " ".join(body.split()) or " ".join(dossier.markdown.split())
        lowered = text.lower()
        positions = [found for token in tokens if (found := lowered.find(token)) >= 0]
        if not positions:
            return text[:SNIPPET_LENGTH] + ("…" if len(text) > SNIPPET_LENGTH else "")
        start = max(0, min(positions) - SNIPPET_LENGTH // 4)
        end = min(len(text), start + SNIPPET_LENGTH)
        start = max(0, end - SNIPPET_LENGTH)
        prefix = "…" if start > 0 else ""
        suffix = "…" if end < len(text) else ""
        return prefix + text[start:end] + suffix

    def search(
        self,
        *,
        query: str | None = None,
        year: int | None = None,
        code: str | None = None,
        cursor: str | None = None,
        limit: int = 50,
    ) -> DossierPage:
        """Rank-ordered page over the dossiers matching every filter.

        ``cursor`` is the last rank of the previous page. Facets count the
        whole filtered set (all filters, before pagination).
        """
        if limit < 1:
            raise InvalidScientificInput("invalid_limit", "limit must be positive", field="limit")
        filtered = self._filtered(query, year, code)
        after: int | None = None
        if cursor is not None:
            try:
                after = int(cursor)
            except ValueError as exc:
                raise InvalidScientificInput(
                    "invalid_cursor", "cursor must be a dossier rank", field="cursor"
                ) from exc
        remaining = [d for d in filtered if after is None or d.rank > after]
        page = remaining[:limit]
        tokens = _distinct(_tokens(query or ""))
        years: dict[int, int] = {}
        codes: dict[str, int] = {}
        for dossier in filtered:
            years[dossier.year] = years.get(dossier.year, 0) + 1
            for item in dossier.codes:
                codes[item] = codes.get(item, 0) + 1
        return DossierPage(
            items=tuple(
                DossierMatch(dossier=dossier, snippet=self._snippet(dossier, tokens))
                for dossier in page
            ),
            next_cursor=str(page[-1].rank) if len(remaining) > limit else None,
            years=dict(sorted(years.items())),
            codes=dict(sorted(codes.items())),
        )

    def ranked(self, question: str) -> tuple[tuple[float, Dossier], ...]:
        """Matching dossiers by score descending, rank ascending."""
        tokens = _distinct(_tokens(question))
        hits = [
            (score, dossier)
            for dossier in self._dossiers
            if (score := self._score(dossier.rank, tokens)) > 0
        ]
        hits.sort(key=lambda pair: (-pair[0], pair[1].rank))
        return tuple(hits)

    def evidence(self, question: str, max_items: int) -> tuple[QAEvidence, ...]:
        """At most ``max_items`` dossiers by search score, with bounded excerpts."""
        tokens = _distinct(_tokens(question))
        return tuple(
            QAEvidence(
                rank=dossier.rank,
                forum=dossier.forum,
                title=dossier.title,
                excerpt=_excerpt(dossier.markdown, tokens, QA_EXCERPT_LIMIT),
            )
            for _, dossier in self.ranked(question)[:max_items]
        )

    async def answer_question(
        self,
        *,
        project_id: uuid.UUID,
        actor: str,
        question: str,
        max_context_items: int,
        max_cost_usd: float,
        ledger: Ledger,
        gateway: ModelGateway | None,
    ) -> QAResult:
        """QA pipeline: select, pack, and (with a gateway) answer under the cap."""
        selected = self.evidence(question, max_context_items)
        if gateway is None:
            return QAResult(
                status="evidence_only",
                answer=None,
                reason=EVIDENCE_ONLY_REASON,
                evidence=selected,
                usage=None,
            )
        if not selected:
            return QAResult(
                status="evidence_only",
                answer=None,
                reason=NO_EVIDENCE_REASON,
                evidence=(),
                usage=None,
            )

        scores = {dossier.rank: score for score, dossier in self.ranked(question)}
        items = tuple(
            EvidenceItem(
                id=str(evidence.rank),
                kind="dossier",
                text=f"{evidence.title}\n\n{evidence.excerpt}",
                relevance=scores[evidence.rank],
            )
            for evidence in selected
        )
        packer = ContextPacker()
        limits = PackingLimits(
            max_input_tokens=QA_USABLE_INPUT_TOKENS,
            max_output_tokens=QA_MAX_OUTPUT_TOKENS,
            max_cost_usd=max_cost_usd,
        )
        packed = packer.pack(
            items, limits, CharRatioCounter(), QA_MODEL_NAME, QA_PROMPT_VERSION
        )
        best = max(packed, key=lambda request: len(request.manifest.included_ids))
        included = set(best.manifest.included_ids)
        sent = tuple(evidence for evidence in selected if str(evidence.rank) in included)
        if not sent:
            return QAResult(
                status="evidence_only",
                answer=None,
                reason=NO_CONTEXT_REASON,
                evidence=(),
                usage=None,
            )

        task = TaskRequest(
            task="analysis.qa",
            model_policy=QA_MODEL_POLICY,
            prompt=_qa_prompt(question, best.text),
            response_schema=QA_RESPONSE_SCHEMA,
            max_output_tokens=QA_MAX_OUTPUT_TOKENS,
            temperature=QA_TEMPERATURE,
        )
        reservation_id = uuid.uuid4()
        entry = LedgerEntry(
            project_id=project_id,
            actor=actor,
            provenance=Provenance(source="api.analysis.qa"),
            reservation_id=reservation_id,
            currency="USD",
            resource="model_tokens",
            quantity=max_cost_usd,
            rate_version="usd=1",
            event_key=f"analysis-qa:{reservation_id}",
        )
        await ledger.reserve(entry)
        try:
            response = gateway.complete(task)
        except BaseException:
            await ledger.release(reservation_id)
            raise
        try:
            await ledger.settle(reservation_id, response.usage.cost_usd)
        except BaseException:
            await ledger.release(reservation_id)
            raise

        answer, citations = _parse_answer(response.structured)
        try:
            verify_references(citations, (str(evidence.rank) for evidence in sent))
        except UnknownReference as exc:
            raise InvalidScientificInput(
                "unverified_references", str(exc), field="citations"
            ) from exc
        return QAResult(
            status="answered",
            answer=answer,
            reason=None,
            evidence=sent,
            usage=response.usage,
        )


def _qa_prompt(question: str, packed: str) -> str:
    return (
        "Answer the question using only the evidence below. "
        "Cite the rank of every dossier you rely on in the citations array. "
        'Respond with JSON exactly like {"answer": "<text>", "citations": ["<rank>"]}.\n\n'
        f"Question: {question}\n\n"
        f"{packed}"
    )


def _parse_answer(structured: dict[str, object] | None) -> tuple[str, list[str]]:
    if not isinstance(structured, dict):
        raise InvalidScientificInput(
            "invalid_model_output", "the model returned no structured answer", field="answer"
        )
    answer = structured.get("answer")
    citations = structured.get("citations", [])
    if not isinstance(answer, str) or not answer.strip():
        raise InvalidScientificInput(
            "invalid_model_output", "the model answer is missing or empty", field="answer"
        )
    if not isinstance(citations, list) or not all(
        isinstance(citation, str) for citation in citations
    ):
        raise InvalidScientificInput(
            "invalid_model_output",
            "citations must be a list of dossier ranks",
            field="citations",
        )
    return answer, [str(citation) for citation in citations]


def gateway_from_env() -> ModelGateway | None:
    """The live QA gateway, when a key and a model registration are configured.

    R19 requires both ``SL_MODEL_API_KEY`` and a registered model policy: a key
    alone returns None (evidence-only). ``SL_MODEL_ID`` names the model;
    ``SL_MODEL_BASE_URL``, ``SL_MODEL_REVISION`` and ``SL_MODEL_PRICE_VERSION``
    complete the registration. Deployments must also register prices for the
    (model, price version) pair, or the gateway fails closed at call time.
    """
    if not os.environ.get(MODEL_KEY_ENV):
        return None
    model_id = os.environ.get("SL_MODEL_ID", "").strip()
    if not model_id:
        return None
    registration = ModelRegistration(
        provider="openai-compatible",
        model_id=model_id,
        revision=os.environ.get("SL_MODEL_REVISION", "unversioned"),
        advertised_context=QA_USABLE_INPUT_TOKENS,
        usable_input=QA_USABLE_INPUT_TOKENS,
        max_output=QA_MAX_OUTPUT_TOKENS,
        tokenizer=RegisteredTokenizer(name="char-ratio", kind="heuristic"),
        release_date=None,
        training_cutoff=None,
        price_version=os.environ.get("SL_MODEL_PRICE_VERSION", "unregistered"),
        approved=True,
    )
    base_url = os.environ.get("SL_MODEL_BASE_URL")
    if base_url:
        return OpenAICompatibleGateway(registration, base_url=base_url)
    return OpenAICompatibleGateway(registration)
