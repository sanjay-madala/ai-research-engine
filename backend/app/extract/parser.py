"""Document parsing into a versioned representation (spec section 5.1 step 1).

The slice parses text/markdown fixtures through a ``DocumentParser`` protocol
(ruling R7); PDF/GROBID parsing is deferred. Every element keeps offsets into
the exact source text and a sha256 text digest, so later stages can resolve an
``EvidenceSpan`` locator against retained text.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import Protocol

SCHEMA_VERSION = "document-representation/1.0"
PARSER_VERSION = "fixture-text/1.0"

SUPPORTED_CONTENT_TYPES = frozenset({"text/markdown", "text/x-markdown", "text/plain"})

_HEADING_RE = re.compile(r"^(#{1,6})\s+")
_TABLE_SEPARATOR_CELL_RE = re.compile(r"^:?-{3,}:?$")
_REFERENCE_LABEL_RE = re.compile(r"^(\[\d+\]|\[\w[\w:.-]*\]|\d+\.)\s*")
_REFERENCES_HEADING_RE = re.compile(r"\b(references|bibliography|works cited)\b")
_APPENDIX_HEADING_RE = re.compile(r"\b(appendix|supplementary material)\b")
_EQUATION_ENVIRONMENTS = frozenset({"equation", "equation*", "align", "align*", "gather", "gather*", "eqnarray"})


def text_digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class OffsetSpan:
    start: int
    end: int

    def text_from(self, source: str) -> str:
        return source[self.start : self.end]


@dataclass(frozen=True)
class Heading:
    level: int
    text: str
    offset: OffsetSpan
    digest: str


@dataclass(frozen=True)
class Paragraph:
    index: int
    text: str
    offset: OffsetSpan
    digest: str


@dataclass(frozen=True)
class Table:
    index: int
    header: tuple[str, ...]
    rows: tuple[tuple[str, ...], ...]
    offset: OffsetSpan
    digest: str

    def column_index(self, name: str) -> int | None:
        normalized = name.strip().casefold()
        for index, cell in enumerate(self.header):
            if cell.strip().casefold() == normalized:
                return index
        return None

    def column(self, index: int) -> tuple[str, ...]:
        return tuple(row[index] for row in self.rows if index < len(row))


@dataclass(frozen=True)
class Equation:
    index: int
    text: str
    offset: OffsetSpan
    digest: str


@dataclass(frozen=True)
class Reference:
    index: int
    label: str
    text: str
    offset: OffsetSpan
    digest: str


@dataclass(frozen=True)
class Section:
    index: int
    heading: Heading
    paragraphs: tuple[Paragraph, ...]
    tables: tuple[Table, ...]
    equations: tuple[Equation, ...]
    references: tuple[Reference, ...]
    is_appendix: bool = False


@dataclass(frozen=True)
class ParsedDocument:
    version_id: str
    source_format: str
    text: str
    digest: str
    sections: tuple[Section, ...]
    schema_version: str = SCHEMA_VERSION
    parser_version: str = PARSER_VERSION

    @property
    def appendix_sections(self) -> tuple[Section, ...]:
        return tuple(section for section in self.sections if section.is_appendix)

    @property
    def paragraphs(self) -> tuple[Paragraph, ...]:
        return tuple(p for section in self.sections for p in section.paragraphs)

    @property
    def tables(self) -> tuple[Table, ...]:
        return tuple(t for section in self.sections for t in section.tables)

    @property
    def equations(self) -> tuple[Equation, ...]:
        return tuple(e for section in self.sections for e in section.equations)

    @property
    def references(self) -> tuple[Reference, ...]:
        return tuple(r for section in self.sections for r in section.references)

    def locate(self, needle: str) -> OffsetSpan | None:
        index = self.text.find(needle)
        if index < 0:
            return None
        return OffsetSpan(index, index + len(needle))

    def locator_for(self, section_index: int, kind: str, element_index: int) -> str:
        return f"section-{section_index}/{kind}-{element_index}"


class UnsupportedFormat(Exception):
    def __init__(self, content_type: str) -> None:
        super().__init__(f"unsupported content type '{content_type}' for the fixture parser")
        self.content_type = content_type


class DocumentParser(Protocol):
    def parse(
        self, version_id: str, content: str, content_type: str = "text/markdown"
    ) -> ParsedDocument: ...


class _SectionBuilder:
    def __init__(self, heading: Heading, is_appendix: bool) -> None:
        self.heading = heading
        self.is_appendix = is_appendix
        self.paragraphs: list[Paragraph] = []
        self.tables: list[Table] = []
        self.equations: list[Equation] = []
        self.references: list[Reference] = []

    def build(self, index: int) -> Section:
        return Section(
            index=index,
            heading=self.heading,
            paragraphs=tuple(self.paragraphs),
            tables=tuple(self.tables),
            equations=tuple(self.equations),
            references=tuple(self.references),
            is_appendix=self.is_appendix,
        )

    def has_content(self) -> bool:
        return bool(self.paragraphs or self.tables or self.equations or self.references)


def _trim_span(source: str, start: int, end: int) -> tuple[str, OffsetSpan]:
    raw = source[start:end]
    stripped = raw.strip()
    if not stripped:
        return "", OffsetSpan(start, start)
    leading = len(raw) - len(raw.lstrip())
    begin = start + leading
    return stripped, OffsetSpan(begin, begin + len(stripped))


def _split_cells(line: str) -> tuple[str, ...]:
    stripped = line.strip().removeprefix("|").removesuffix("|")
    return tuple(cell.strip() for cell in stripped.split("|"))


def _is_separator_row(cells: tuple[str, ...]) -> bool:
    return bool(cells) and all(_TABLE_SEPARATOR_CELL_RE.match(cell) for cell in cells)


def _equation_environment(stripped: str) -> str | None:
    match = re.match(r"^\\begin\{([\w*]+)\}", stripped)
    if match and match.group(1) in _EQUATION_ENVIRONMENTS:
        return match.group(1)
    return None


class FixtureTextParser:
    """Parses markdown/text fixtures; PDF is out of scope (ruling R7)."""

    def parse(
        self, version_id: str, content: str, content_type: str = "text/markdown"
    ) -> ParsedDocument:
        if content_type not in SUPPORTED_CONTENT_TYPES:
            raise UnsupportedFormat(content_type)
        source_format = "text" if content_type == "text/plain" else "markdown"
        lines = content.splitlines(keepends=True)
        line_starts: list[int] = []
        position = 0
        for line in lines:
            line_starts.append(position)
            position += len(line)

        sections: list[Section] = []
        builder = _SectionBuilder(
            Heading(level=0, text="", offset=OffsetSpan(0, 0), digest=text_digest("")),
            is_appendix=False,
        )
        appendix_level: int | None = None
        pending: list[int] = []

        def flush_paragraph() -> None:
            if not pending:
                return
            start = line_starts[pending[0]]
            last = pending[-1]
            end = line_starts[last] + len(lines[last].rstrip("\r\n"))
            text, span = _trim_span(content, start, end)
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
            if builder.has_content():
                sections.append(builder.build(len(sections)))
            builder = _SectionBuilder(builder.heading, builder.is_appendix)

        index = 0
        while index < len(lines):
            line = lines[index]
            stripped = line.strip()
            if not stripped:
                flush_paragraph()
                index += 1
                continue

            heading_match = _HEADING_RE.match(line.lstrip()) if source_format == "markdown" else None
            if heading_match:
                flush_paragraph()
                flush_section()
                level = len(heading_match.group(1))
                raw = line.rstrip("\r\n")
                prefix = len(raw) - len(raw.lstrip()) + heading_match.end()
                title = raw[prefix:].rstrip()
                start = line_starts[index] + prefix
                heading = Heading(
                    level=level,
                    text=title,
                    offset=OffsetSpan(start, start + len(title)),
                    digest=text_digest(title),
                )
                folded = title.casefold()
                if _APPENDIX_HEADING_RE.search(folded):
                    appendix_level = level
                elif appendix_level is not None and level <= appendix_level:
                    appendix_level = None
                is_appendix = appendix_level is not None
                builder = _SectionBuilder(heading, is_appendix=is_appendix)
                index += 1
                continue

            if stripped.startswith("|"):
                flush_paragraph()
                block = [index]
                while index + 1 < len(lines) and lines[index + 1].strip().startswith("|"):
                    index += 1
                    block.append(index)
                rows = [_split_cells(lines[i]) for i in block]
                rows = [row for row in rows if not _is_separator_row(row)]
                if rows:
                    header, body = rows[0], tuple(rows[1:])
                    start = line_starts[block[0]] + (
                        len(lines[block[0]]) - len(lines[block[0]].lstrip())
                    )
                    end = line_starts[block[-1]] + len(lines[block[-1]].rstrip("\r\n"))
                    builder.tables.append(
                        Table(
                            index=len(builder.tables),
                            header=header,
                            rows=body,
                            offset=OffsetSpan(start, end),
                            digest=text_digest(content[start:end]),
                        )
                    )
                index += 1
                continue

            environment = _equation_environment(stripped)
            single_line = (
                stripped.startswith("$$") and stripped.endswith("$$") and len(stripped) > 4
            ) or (stripped.startswith("\\[") and stripped.endswith("\\]"))
            if stripped.startswith(("$$", "\\[")) or environment:
                flush_paragraph()
                block = [index]
                if environment:
                    closing = f"\\end{{{environment}}}"
                    while closing not in lines[index]:
                        index += 1
                        if index >= len(lines):
                            raise ValueError("unterminated equation environment")
                        block.append(index)
                elif single_line:
                    pass
                else:
                    opener = "$$" if stripped.startswith("$$") else "\\["
                    closer = "$$" if opener == "$$" else "\\]"
                    while True:
                        probe = lines[index]
                        if index == block[0]:
                            probe = probe[len(opener) :]
                        if closer in probe:
                            break
                        index += 1
                        if index >= len(lines):
                            raise ValueError("unterminated equation block")
                        block.append(index)
                start = line_starts[block[0]] + (
                    len(lines[block[0]]) - len(lines[block[0]].lstrip())
                )
                end = line_starts[block[-1]] + len(lines[block[-1]].rstrip("\r\n"))
                raw_text = content[start:end]
                inner = raw_text
                if environment:
                    inner = re.sub(r"^\\begin\{[\w*]+\}", "", inner)
                    inner = re.sub(r"\\end\{[\w*]+\}$", "", inner)
                else:
                    inner = re.sub(r"^\$\$|\\\[", "", inner)
                    inner = re.sub(r"\$\$$|\\\]$", "", inner)
                inner = inner.strip()
                builder.equations.append(
                    Equation(
                        index=len(builder.equations),
                        text=inner,
                        offset=OffsetSpan(start, end),
                        digest=text_digest(raw_text),
                    )
                )
                index += 1
                continue

            if _REFERENCES_HEADING_RE.search(builder.heading.text.casefold()):
                flush_paragraph()
                raw = line.rstrip("\r\n")
                leading = len(raw) - len(raw.lstrip())
                text = raw.strip()
                start = line_starts[index] + leading
                label_match = _REFERENCE_LABEL_RE.match(text)
                label = label_match.group(1) if label_match else ""
                builder.references.append(
                    Reference(
                        index=len(builder.references),
                        label=label,
                        text=text,
                        offset=OffsetSpan(start, start + len(text)),
                        digest=text_digest(text),
                    )
                )
                index += 1
                continue

            pending.append(index)
            index += 1

        flush_paragraph()
        flush_section()
        return ParsedDocument(
            version_id=version_id,
            source_format=source_format,
            text=content,
            digest=text_digest(content),
            sections=tuple(sections),
        )
