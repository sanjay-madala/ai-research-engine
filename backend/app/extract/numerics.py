"""Second numerical pass (spec section 5.1 step 4).

Re-reads numbers against tables, separates percentage points from relative
percentages (and from absolute levels), and flags unreadable math, ambiguous
columns and conflicting numbers for inspection with the reason attached. A
number that is not present is never inferred as zero.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum
from typing import Literal

from app.extract.parser import ParsedDocument, Table

NumericStatus = Literal["verified", "conflict", "ambiguous", "unreadable"]


class NumericKind(StrEnum):
    ABSOLUTE = "absolute"
    PERCENTAGE_POINTS = "percentage_points"
    RELATIVE_PERCENTAGE = "relative_percentage"


@dataclass(frozen=True)
class NumericFinding:
    status: NumericStatus
    reason: str
    text: str
    value: float | None
    kind: NumericKind | None
    locator: str


@dataclass(frozen=True)
class NumericReport:
    findings: tuple[NumericFinding, ...]

    @property
    def flagged(self) -> tuple[NumericFinding, ...]:
        return tuple(f for f in self.findings if f.status != "verified")

    def with_status(self, status: NumericStatus) -> tuple[NumericFinding, ...]:
        return tuple(f for f in self.findings if f.status == status)


_PP = re.compile(r"(?P<value>\d+(?:\.\d+)?)\s*(?:pp|percentage points?)", re.IGNORECASE)
_PERCENT = re.compile(r"(?P<value>\d+(?:\.\d+)?)\s*%")
_RANGE = re.compile(
    r"from\s+(?P<low>\d+(?:\.\d+)?)\s*%\s+to\s+(?P<high>\d+(?:\.\d+)?)\s*%", re.IGNORECASE
)
_PLAIN = re.compile(r"(?<![\w.])(?P<value>\d+(?:\.\d+)?)(?![\w%])(?!\.\d)")
_CHANGE_VERB = re.compile(
    r"\b(improv\w*|reduc\w*|increas\w*|decreas\w*|drop\w*|gain\w*|ris\w*|rose)\b", re.IGNORECASE
)
_RELATIVE_WORD = re.compile(r"\brelative\b|\brel\.", re.IGNORECASE)
_METRIC_WORDS = (
    "accuracy",
    "error",
    "latency",
    "throughput",
    "f1",
    "precision",
    "recall",
    "loss",
    "perplexity",
    "score",
    "cost",
    "time",
    "memory",
)
_GENERIC_HEADERS = frozenset({"", "value", "val", "delta", "δ", "?", "score"})
_UNREADABLE_MARKERS = re.compile(r"\?\?|\[\?\]|\bN/A\b|\bTODO\b|\\text\{\.\.\.\}")
_TOLERANCE = 0.05


def _cell_number(cell: str) -> float | None:
    match = re.fullmatch(r"[-+]?\d+(?:\.\d+)?\s*%?", cell.strip())
    if not match:
        return None
    return float(cell.strip().rstrip("%"))


def _close(left: float, right: float) -> bool:
    return abs(left - right) <= _TOLERANCE


def _metric_near(text: str, position: int) -> str | None:
    window = text[max(0, position - 40) : position].casefold()
    best: tuple[int, str] | None = None
    for metric in _METRIC_WORDS:
        found = window.rfind(metric)
        if found >= 0 and (best is None or found > best[0]):
            best = (found, metric)
    return best[1] if best else None


def _table_lookup(
    metric: str, tables: tuple[tuple[Table, str], ...]
) -> tuple[NumericStatus, str, list[float]] | None:
    for table, table_locator in tables:
        header_hits = [
            index
            for index, header in enumerate(table.header)
            if metric in header.casefold()
        ]
        row_hits = [row for row in table.rows if row and metric in row[0].casefold()]
        if not header_hits and not row_hits:
            continue
        values: list[float] = []
        for index in header_hits:
            for row in table.rows:
                if index < len(row) and (found := _cell_number(row[index])) is not None:
                    values.append(found)
        for row in row_hits:
            for cell in row[1:]:
                if (found := _cell_number(cell)) is not None:
                    values.append(found)
        if len(header_hits) + len(row_hits) > 1:
            return (
                "ambiguous",
                f"metric '{metric}' matches more than one column or row in {table_locator}",
                values,
            )
        if not values:
            return (
                "unreadable",
                f"metric '{metric}' is present in {table_locator} but has no numeric values",
                values,
            )
        return "verified", f"metric '{metric}' resolved in {table_locator}", values
    return None


def _ambiguous_columns(table: Table, locator: str) -> list[NumericFinding]:
    findings: list[NumericFinding] = []
    folded = [header.casefold().strip() for header in table.header]
    duplicates = sorted({header for header in folded if header and folded.count(header) > 1})
    if duplicates:
        findings.append(
            NumericFinding(
                status="ambiguous",
                reason=f"duplicate header names: {', '.join(duplicates)}",
                text=" | ".join(table.header),
                value=None,
                kind=None,
                locator=locator,
            )
        )
    numeric_columns = [
        index
        for index in range(len(table.header))
        if any(
            _cell_number(row[index]) is not None for row in table.rows if index < len(row)
        )
    ]
    generic = [table.header[index] for index in numeric_columns if folded[index] in _GENERIC_HEADERS]
    if generic and len(table.rows) >= 2:
        findings.append(
            NumericFinding(
                status="ambiguous",
                reason=f"column '{generic[0]}' has no metric name; its values cannot be attributed",
                text=" | ".join(table.header),
                value=None,
                kind=None,
                locator=locator,
            )
        )
    return findings


def _unreadable_reason(text: str) -> str | None:
    marker = _UNREADABLE_MARKERS.search(text)
    if marker:
        return f"unreadable math marker '{marker.group(0)}'"
    if text.count("{") != text.count("}"):
        return "unbalanced braces in equation"
    return None


def second_numerical_pass(document: ParsedDocument) -> NumericReport:
    tables: tuple[tuple[Table, str], ...] = tuple(
        (table, document.locator_for(section.index, "table", table.index))
        for section in document.sections
        for table in section.tables
    )
    findings: list[NumericFinding] = []
    for section in document.sections:
        for paragraph in section.paragraphs:
            findings.extend(_check_paragraph(document, section.index, paragraph.index, paragraph.text, tables))
        for equation in section.equations:
            reason = _unreadable_reason(equation.text)
            if reason:
                findings.append(
                    NumericFinding(
                        status="unreadable",
                        reason=reason,
                        text=equation.text,
                        value=None,
                        kind=None,
                        locator=document.locator_for(section.index, "equation", equation.index),
                    )
                )
        for table in section.tables:
            findings.extend(
                _ambiguous_columns(table, document.locator_for(section.index, "table", table.index))
            )
    return NumericReport(findings=tuple(findings))


def _check_paragraph(
    document: ParsedDocument,
    section_index: int,
    paragraph_index: int,
    text: str,
    tables: tuple[tuple[Table, str], ...],
) -> list[NumericFinding]:
    locator = document.locator_for(section_index, "paragraph", paragraph_index)
    findings: list[NumericFinding] = []
    consumed: list[tuple[int, int]] = []

    def is_consumed(start: int, end: int) -> bool:
        return any(a <= start and end <= b for a, b in consumed)

    for match in _RANGE.finditer(text):
        low, high = float(match.group("low")), float(match.group("high"))
        findings.append(
            NumericFinding(
                status="verified",
                reason="difference between two percentages is in percentage points",
                text=match.group(0),
                value=round(high - low, 6),
                kind=NumericKind.PERCENTAGE_POINTS,
                locator=locator,
            )
        )
        consumed.append(match.span())

    for match in _PP.finditer(text):
        findings.append(
            NumericFinding(
                status="verified",
                reason="explicit percentage points",
                text=match.group(0),
                value=float(match.group("value")),
                kind=NumericKind.PERCENTAGE_POINTS,
                locator=locator,
            )
        )
        consumed.append(match.span())

    for match in _PERCENT.finditer(text):
        if is_consumed(*match.span()):
            continue
        before = text[max(0, match.start() - 30) : match.start()]
        after = text[match.end() : match.end() + 20]
        if _RELATIVE_WORD.search(after) or _RELATIVE_WORD.search(before):
            kind = NumericKind.RELATIVE_PERCENTAGE
            reason = "explicitly relative percentage"
        elif re.match(r"\s*to\s+\d", after):
            kind = NumericKind.ABSOLUTE
            reason = "lower bound of a percentage range is a level, not a change"
        elif re.search(r"\bby\s+$", before, re.IGNORECASE):
            kind = NumericKind.RELATIVE_PERCENTAGE
            reason = "change stated with 'by' is relative"
        elif re.search(r"\bto\s+$", before, re.IGNORECASE) or not _CHANGE_VERB.search(before):
            kind = NumericKind.ABSOLUTE
            reason = "percentage level, not a change"
        else:
            kind = NumericKind.RELATIVE_PERCENTAGE
            reason = "change verb without 'to' is relative"
        findings.append(
            NumericFinding(
                status="verified",
                reason=reason,
                text=match.group(0),
                value=float(match.group("value")),
                kind=kind,
                locator=locator,
            )
        )
        consumed.append(match.span())

    for match in _PLAIN.finditer(text):
        if is_consumed(*match.span()):
            continue
        metric = _metric_near(text, match.start())
        if metric is None:
            continue
        lookup = _table_lookup(metric, tables)
        if lookup is None:
            continue
        status, reason, values = lookup
        value = float(match.group("value"))
        if status == "verified" and not any(_close(value, found) for found in values):
            status = "conflict"
            reason = (
                f"text reports {value:g} for {metric} but the table has "
                f"{', '.join(f'{v:g}' for v in values)}"
            )
        elif status == "verified":
            reason = f"text value {value:g} for {metric} matches the table"
        findings.append(
            NumericFinding(
                status=status,
                reason=reason,
                text=match.group(0),
                value=value,
                kind=NumericKind.ABSOLUTE,
                locator=locator,
            )
        )
    return findings
