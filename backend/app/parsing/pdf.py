"""PDF parsing into the versioned document representation (spec 5.1 step 1, 14).

Ruling R18: pypdf supplies the page text and pdfplumber supplies table
structure ("GROBID or equivalent"). The retained text is the pypdf reading
order joined page by page, and every element offset resolves against it.
"""

from __future__ import annotations

import io
import logging
import re
from dataclasses import dataclass

import pdfplumber
from pypdf import PdfReader
from pypdf.errors import PdfReadError

from app.extract.parser import (
    Equation,
    Heading,
    OffsetSpan,
    Paragraph,
    ParsedDocument,
    Reference,
    Section,
    Table,
    text_digest,
)

PARSER_VERSION = "pdf-pypdf-pdfplumber/1.0"

logger = logging.getLogger(__name__)

_SUPPORTED_CONTENT_TYPES = frozenset({"application/pdf"})

_NUMBERED_HEADING_RE = re.compile(r"^(\d{1,2}(?:\.\d{1,2})*)\.?\s+([A-Z][^.]{0,90})$")
_KEYWORD_HEADING_RE = re.compile(
    r"^(references|bibliography|works cited|appendix|supplementary material)\b",
    re.IGNORECASE,
)
_REFERENCES_HEADING_RE = re.compile(r"\b(references|bibliography|works cited)\b", re.IGNORECASE)
_APPENDIX_HEADING_RE = re.compile(r"\b(appendix|supplementary material)\b", re.IGNORECASE)
_REFERENCE_LABEL_RE = re.compile(r"^(\[\d+\]|\[\w[\w:.-]*\]|\d+\.)\s*")
_EQUATION_NUMBER_RE = re.compile(r"\(\d+[a-z]?\)\s*$")
_MATH_SYMBOLS_RE = re.compile(r"[=∑∫√±×÷∞∂∇≤≥≈<>αβγδεζηθικλμνξπρστυφχψωΓΔΘΛΞΠΣΦΨΩ]")
_ALNUM_RE = re.compile(r"[A-Za-z0-9]")

_KNOWN_HEADINGS = frozenset(
    {
        "abstract",
        "introduction",
        "related work",
        "background",
        "method",
        "methods",
        "approach",
        "experiments",
        "experimental setup",
        "results",
        "discussion",
        "conclusion",
        "conclusions",
        "acknowledgments",
        "acknowledgements",
    }
)


@dataclass(frozen=True)
class _RawTable:
    header: tuple[str, ...]
    rows: tuple[tuple[str, ...], ...]
    span: OffsetSpan


class _SectionBuilder:
    def __init__(self, heading: Heading, is_appendix: bool) -> None:
        self.heading = heading
        self.is_appendix = is_appendix
        self.paragraphs: list[Paragraph] = []
        self.equations: list[Equation] = []
        self.references: list[Reference] = []

    def build(self, index: int, tables: tuple[Table, ...] = ()) -> Section:
        return Section(
            index=index,
            heading=self.heading,
            paragraphs=tuple(self.paragraphs),
            tables=tables,
            equations=tuple(self.equations),
            references=tuple(self.references),
            is_appendix=self.is_appendix,
        )

    def has_content(self) -> bool:
        return bool(self.paragraphs or self.equations or self.references)


def _trimmed_span(source: str, start: int, end: int) -> tuple[str, OffsetSpan]:
    raw = source[start:end]
    stripped = raw.strip()
    if not stripped:
        return "", OffsetSpan(start, start)
    leading = len(raw) - len(raw.lstrip())
    begin = start + leading
    return stripped, OffsetSpan(begin, begin + len(stripped))


def _line_span(line: str, line_start: int) -> tuple[str, OffsetSpan]:
    raw = line.rstrip("\r\n")
    leading = len(raw) - len(raw.lstrip())
    text = raw.strip()
    begin = line_start + leading
    return text, OffsetSpan(begin, begin + len(text))


def _heading_level(line: str, *, allow_title: bool) -> int | None:
    stripped = line.strip()
    if not stripped:
        return None
    if (
        len(stripped) <= 60
        and not stripped.endswith(".")
        and _KEYWORD_HEADING_RE.match(stripped)
    ):
        return 1
    numbered = _NUMBERED_HEADING_RE.match(stripped)
    if numbered:
        return min(1 + numbered.group(1).count("."), 6)
    folded = stripped.casefold().rstrip(":").strip()
    if folded in _KNOWN_HEADINGS:
        return 1
    has_letters = any(character.isalpha() for character in stripped)
    if (
        has_letters
        and stripped == stripped.upper()
        and len(stripped) <= 60
        and len(stripped.split()) <= 6
    ):
        return 1
    if (
        allow_title
        and has_letters
        and len(stripped) <= 100
        and len(stripped.split()) <= 15
        and not stripped.endswith((".", ";", ",", ":"))
    ):
        return 1
    return None


def _looks_like_equation(line: str) -> bool:
    stripped = line.strip()
    if not stripped or len(stripped) > 160 or stripped.endswith("."):
        return False
    if "=" not in stripped and not _MATH_SYMBOLS_RE.search(stripped):
        return False
    if _EQUATION_NUMBER_RE.search(stripped):
        return True
    return bool(_MATH_SYMBOLS_RE.search(stripped)) and bool(_ALNUM_RE.search(stripped))


def _join_pages(page_texts: list[str]) -> tuple[str, list[tuple[int, int]]]:
    parts: list[str] = []
    page_spans: list[tuple[int, int]] = []
    position = 0
    for page_text in page_texts:
        if not page_text:
            page_spans.append((position, position))
            continue
        if position:
            parts.append("\n\n")
            position += 2
        start = position
        parts.append(page_text)
        position += len(page_text)
        page_spans.append((start, position))
    return "".join(parts), page_spans


def _locate_table(page_text: str, rows: list[tuple[str, ...]]) -> tuple[int, int] | None:
    """Return the page-relative span of a table when every cell is found.

    Cells are matched with flexible whitespace so line breaks inside a cell
    (pypdf) still match the single-space rendering (pdfplumber). A table whose
    cells cannot all be found in order is rejected rather than given a
    silently partial or page-wide span.
    """
    position = 0
    begin: int | None = None
    end: int | None = None
    for row in rows:
        for cell in row:
            words = cell.split()
            if not words:
                continue
            pattern = re.compile(r"\s+".join(re.escape(word) for word in words))
            match = pattern.search(page_text, position)
            if match is None:
                return None
            if begin is None:
                begin = match.start()
            end = match.end()
            position = end
    if begin is None or end is None:
        return None
    return begin, end


def _extract_tables(
    content: bytes, page_texts: list[str], page_spans: list[tuple[int, int]]
) -> list[_RawTable]:
    tables: list[_RawTable] = []
    try:
        with pdfplumber.open(io.BytesIO(content)) as pdf:
            for page_index, page in enumerate(pdf.pages):
                page_text = page_texts[page_index] if page_index < len(page_texts) else ""
                page_start = page_spans[page_index][0] if page_index < len(page_spans) else 0
                for raw_table in page.extract_tables():
                    rows = [
                        tuple(" ".join((cell or "").split()) for cell in row)
                        for row in raw_table
                    ]
                    rows = [row for row in rows if any(row)]
                    if not rows:
                        continue
                    located = _locate_table(page_text, rows)
                    if located is None:
                        logger.warning(
                            "dropping a table on page %d: its cells were not found "
                            "in the extracted page text",
                            page_index + 1,
                        )
                        continue
                    begin, end = located
                    tables.append(
                        _RawTable(
                            header=rows[0],
                            rows=tuple(rows[1:]),
                            span=OffsetSpan(page_start + begin, page_start + end),
                        )
                    )
    except Exception as error:
        raise ValueError(f"could not extract tables from the PDF: {error}") from error
    return tables


def _build_sections(
    source: str, table_spans: list[OffsetSpan]
) -> tuple[Section, ...]:
    lines = source.splitlines(keepends=True)
    line_starts: list[int] = []
    position = 0
    for line in lines:
        line_starts.append(position)
        position += len(line)

    preamble = Heading(
        level=0, text="", offset=OffsetSpan(0, 0), digest=text_digest("")
    )
    builders: list[_SectionBuilder] = []
    builder = _SectionBuilder(preamble, is_appendix=False)
    appendix_level: int | None = None
    pending: list[int] = []
    first_content_line = True

    def flush_paragraph() -> None:
        if not pending:
            return
        start = line_starts[pending[0]]
        last = pending[-1]
        end = line_starts[last] + len(lines[last].rstrip("\r\n"))
        text, span = _trimmed_span(source, start, end)
        if text:
            builder.paragraphs.append(
                Paragraph(
                    index=len(builder.paragraphs),
                    text=text,
                    offset=span,
                    digest=text_digest(text),
                )
            )
        pending.clear()

    def flush_section() -> None:
        nonlocal builder
        if builder.has_content() or builder.heading.level > 0:
            builders.append(builder)
        builder = _SectionBuilder(builder.heading, builder.is_appendix)

    index = 0
    while index < len(lines):
        line = lines[index]
        stripped = line.strip()
        line_start = line_starts[index]
        if not stripped:
            flush_paragraph()
            index += 1
            continue

        line_end = line_start + len(line.rstrip("\r\n"))
        inside_table = any(
            line_start < span.end and line_end > span.start for span in table_spans
        )
        if inside_table:
            flush_paragraph()
            first_content_line = False
            index += 1
            continue

        level = _heading_level(stripped, allow_title=first_content_line)
        first_content_line = False
        if level is not None:
            flush_paragraph()
            flush_section()
            title, span = _line_span(line, line_start)
            heading = Heading(
                level=level, text=title, offset=span, digest=text_digest(title)
            )
            folded = title.casefold()
            if _APPENDIX_HEADING_RE.search(folded):
                appendix_level = level
            elif appendix_level is not None and level <= appendix_level:
                appendix_level = None
            builder = _SectionBuilder(heading, is_appendix=appendix_level is not None)
            index += 1
            continue

        if _REFERENCES_HEADING_RE.search(builder.heading.text.casefold()):
            flush_paragraph()
            text, span = _line_span(line, line_start)
            label_match = _REFERENCE_LABEL_RE.match(text)
            builder.references.append(
                Reference(
                    index=len(builder.references),
                    label=label_match.group(1) if label_match else "",
                    text=text,
                    offset=span,
                    digest=text_digest(text),
                )
            )
            index += 1
            continue

        if _looks_like_equation(stripped):
            flush_paragraph()
            text, span = _line_span(line, line_start)
            builder.equations.append(
                Equation(
                    index=len(builder.equations),
                    text=text,
                    offset=span,
                    digest=text_digest(text),
                )
            )
            index += 1
            continue

        pending.append(index)
        index += 1

    flush_paragraph()
    flush_section()

    if not builders:
        return (builder.build(0),)

    return tuple(
        entry.build(entry_index) for entry_index, entry in enumerate(builders)
    )


class PdfTextParser:
    """Parses PDF bytes: pypdf for text, pdfplumber for tables (ruling R18)."""

    def parse(
        self, version_id: str, content: bytes, content_type: str = "application/pdf"
    ) -> ParsedDocument:
        if content_type not in _SUPPORTED_CONTENT_TYPES:
            raise ValueError(f"unsupported content type '{content_type}' for the PDF parser")
        if not content:
            raise ValueError("empty PDF document: no bytes to parse")
        try:
            reader = PdfReader(io.BytesIO(content))
        except PdfReadError as error:
            raise ValueError(f"not a readable PDF: {error}") from error
        if reader.is_encrypted and not reader.decrypt(""):
            raise ValueError("encrypted PDF document: a password is required to read it")
        if len(reader.pages) == 0:
            raise ValueError("empty PDF document: it has no pages")

        page_texts = [page.extract_text() or "" for page in reader.pages]
        retained, page_spans = _join_pages(page_texts)
        raw_tables = _extract_tables(content, page_texts, page_spans)
        sections = _build_sections(retained, [table.span for table in raw_tables])
        sections = _attach_tables(sections, raw_tables, retained)

        return ParsedDocument(
            version_id=version_id,
            source_format="pdf",
            text=retained,
            digest=text_digest(retained),
            sections=sections,
            parser_version=PARSER_VERSION,
        )


def _attach_tables(
    sections: tuple[Section, ...], raw_tables: list[_RawTable], retained: str
) -> tuple[Section, ...]:
    attached: dict[int, list[Table]] = {}
    for raw_table in raw_tables:
        target = 0
        for section_index, section in enumerate(sections):
            if section.heading.offset.start <= raw_table.span.start:
                target = section_index
        section_tables = attached.setdefault(target, [])
        section_tables.append(
            Table(
                index=len(section_tables),
                header=raw_table.header,
                rows=raw_table.rows,
                offset=raw_table.span,
                digest=text_digest(retained[raw_table.span.start : raw_table.span.end]),
            )
        )
    if not attached:
        return sections
    result: list[Section] = []
    for section_index, section in enumerate(sections):
        found_tables = attached.get(section_index)
        if not found_tables:
            result.append(section)
            continue
        result.append(
            Section(
                index=section.index,
                heading=section.heading,
                paragraphs=section.paragraphs,
                tables=tuple(found_tables),
                equations=section.equations,
                references=section.references,
                is_appendix=section.is_appendix,
            )
        )
    return tuple(result)
