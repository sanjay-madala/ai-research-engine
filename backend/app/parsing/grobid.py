"""GROBID TEI adapter (spec 14 parsing, ruling R18).

Optional parser behind ``GROBID_URL``: POSTs the PDF to
``/api/processFulltextDocument`` and maps the returned TEI XML into the same
``ParsedDocument`` representation as the pypdf/pdfplumber parser. Raises
``ParserUnavailable`` when the service is not configured or unreachable.
"""

from __future__ import annotations

import os
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field

import httpx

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
from app.parsing.base import ParserUnavailable

PARSER_VERSION = "grobid-tei/1.0"
DEFAULT_TIMEOUT_SECONDS = 60.0

_TEI_NS = "http://www.tei-c.org/ns/1.0"
_XML_ID = "{http://www.w3.org/XML/1998/namespace}id"
_APPENDIX_HEADING_RE = re.compile(r"\b(appendix|supplementary material)\b", re.IGNORECASE)
_APPENDIX_TYPES = frozenset({"annex", "appendix"})


def _q(tag: str) -> str:
    return f"{{{_TEI_NS}}}{tag}"


def _normalize(element: ET.Element) -> str:
    return " ".join("".join(element.itertext()).split())


class _TextBuilder:
    def __init__(self) -> None:
        self._parts: list[str] = []
        self._length = 0

    def add(self, text: str) -> OffsetSpan:
        if self._parts:
            self._parts.append("\n\n")
            self._length += 2
        start = self._length
        self._parts.append(text)
        self._length += len(text)
        return OffsetSpan(start, self._length)

    def here(self) -> OffsetSpan:
        return OffsetSpan(self._length, self._length)

    def text(self) -> str:
        return "".join(self._parts)


@dataclass
class _SectionDraft:
    heading: Heading
    is_appendix: bool
    paragraphs: list[Paragraph] = field(default_factory=list)
    tables: list[Table] = field(default_factory=list)
    equations: list[Equation] = field(default_factory=list)
    references: list[Reference] = field(default_factory=list)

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


class GrobidParser:
    """Parses PDFs through a GROBID service when ``GROBID_URL`` is configured."""

    def __init__(
        self, base_url: str | None = None, timeout: float = DEFAULT_TIMEOUT_SECONDS
    ) -> None:
        self._base_url = base_url
        self._timeout = timeout

    def parse(
        self, version_id: str, content: bytes, content_type: str = "application/pdf"
    ) -> ParsedDocument:
        base_url = (self._base_url or os.environ.get("GROBID_URL") or "").rstrip("/")
        if not base_url:
            raise ParserUnavailable("GROBID_URL is not configured")
        try:
            response = httpx.post(
                f"{base_url}/api/processFulltextDocument",
                files={"input": ("document.pdf", content, content_type)},
                timeout=self._timeout,
            )
        except httpx.HTTPError as error:
            raise ParserUnavailable(f"GROBID is unreachable at {base_url}: {error}") from error
        if response.status_code != 200:
            raise ParserUnavailable(
                f"GROBID returned HTTP {response.status_code} from {base_url}"
            )
        return parse_tei(version_id, response.text)


def parse_tei(version_id: str, tei_xml: str) -> ParsedDocument:
    if not tei_xml.strip():
        raise ValueError("GROBID returned an empty TEI response")
    try:
        root = ET.fromstring(tei_xml)
    except ET.ParseError as error:
        raise ValueError(f"GROBID returned invalid TEI XML: {error}") from error

    builder = _TextBuilder()
    drafts: list[_SectionDraft] = []
    body = root.find(f"{_q('text')}/{_q('body')}")
    back = root.find(f"{_q('text')}/{_q('back')}")
    if body is None and back is None:
        raise ValueError("GROBID returned TEI without a body or back matter")
    if body is not None:
        _walk(body, builder, drafts, depth=1, appendix=False, current=None)
    if back is not None:
        _walk(back, builder, drafts, depth=1, appendix=False, current=None)

    text = builder.text()
    sections = tuple(draft.build(index) for index, draft in enumerate(drafts))
    if not sections:
        sections = (_empty_section(),)
    return ParsedDocument(
        version_id=version_id,
        source_format="pdf",
        text=text,
        digest=text_digest(text),
        sections=sections,
        parser_version=PARSER_VERSION,
    )


def _empty_section() -> Section:
    return Section(
        index=0,
        heading=Heading(level=0, text="", offset=OffsetSpan(0, 0), digest=text_digest("")),
        paragraphs=(),
        tables=(),
        equations=(),
        references=(),
        is_appendix=False,
    )


_DIRECT_CONTENT_TAGS = frozenset(
    {_q("p"), _q("formula"), _q("table"), _q("listBibl"), _q("figure")}
)


def _walk(
    container: ET.Element,
    builder: _TextBuilder,
    drafts: list[_SectionDraft],
    depth: int,
    appendix: bool,
    current: _SectionDraft | None,
) -> None:
    if current is None and any(child.tag in _DIRECT_CONTENT_TAGS for child in container):
        heading = Heading(level=0, text="", offset=builder.here(), digest=text_digest(""))
        current = _SectionDraft(heading=heading, is_appendix=appendix)
        drafts.append(current)
    for child in container:
        if child.tag == _q("div"):
            head = child.find(_q("head"))
            heading_text = _normalize(head) if head is not None else ""
            span = builder.add(heading_text) if heading_text else builder.here()
            heading = Heading(
                level=depth,
                text=heading_text,
                offset=span,
                digest=text_digest(heading_text),
            )
            is_appendix = (
                appendix
                or (child.get("type") or "") in _APPENDIX_TYPES
                or bool(_APPENDIX_HEADING_RE.search(heading_text))
            )
            draft = _SectionDraft(heading=heading, is_appendix=is_appendix)
            drafts.append(draft)
            _walk(child, builder, drafts, depth + 1, is_appendix, draft)
        elif current is not None and child.tag == _q("p"):
            _add_paragraph(builder, current, child)
        elif current is not None and child.tag == _q("formula"):
            _add_equation(builder, current, child)
        elif current is not None and child.tag == _q("table"):
            _add_table(builder, current, child)
        elif current is not None and child.tag == _q("figure"):
            _add_figure(builder, current, child)
        elif current is not None and child.tag == _q("listBibl"):
            _add_references(builder, current, child)
        elif child.tag == _q("note"):
            _walk(child, builder, drafts, depth, appendix, current)


def _add_paragraph(builder: _TextBuilder, draft: _SectionDraft, element: ET.Element) -> None:
    text = _normalize(element)
    if not text:
        return
    span = builder.add(text)
    draft.paragraphs.append(
        Paragraph(
            index=len(draft.paragraphs),
            text=text,
            offset=span,
            digest=text_digest(text),
        )
    )


def _add_equation(builder: _TextBuilder, draft: _SectionDraft, element: ET.Element) -> None:
    text = _normalize(element)
    if not text:
        return
    span = builder.add(text)
    draft.equations.append(
        Equation(
            index=len(draft.equations),
            text=text,
            offset=span,
            digest=text_digest(text),
        )
    )


def _add_figure(builder: _TextBuilder, draft: _SectionDraft, element: ET.Element) -> None:
    """GROBID wraps tables in ``<figure type="table">`` with a caption."""
    table = element.find(_q("table"))
    if table is None:
        table = element.find(f".//{_q('table')}")
    if table is None:
        return
    captions: list[str] = []
    head = element.find(_q("head"))
    if head is not None:
        captions.append(_normalize(head))
    fig_desc = element.find(_q("figDesc"))
    if fig_desc is not None:
        captions.append(_normalize(fig_desc))
    _add_table(builder, draft, table, captions)


def _add_table(
    builder: _TextBuilder,
    draft: _SectionDraft,
    element: ET.Element,
    captions: list[str] | None = None,
) -> None:
    header: tuple[str, ...] | None = None
    rows: list[tuple[str, ...]] = []
    for row in element.findall(_q("row")):
        cells = tuple(_normalize(cell) for cell in row.findall(_q("cell")))
        if row.get("role") == "head" and header is None:
            header = cells
        else:
            rows.append(cells)
    if header is None:
        if not rows:
            return
        header, rows = rows[0], rows[1:]
    caption_lines = [caption for caption in captions or [] if caption]
    canonical = "\n".join(
        [*caption_lines, *(" | ".join(row) for row in (header, *rows))]
    )
    span = builder.add(canonical)
    draft.tables.append(
        Table(
            index=len(draft.tables),
            header=header,
            rows=tuple(rows),
            offset=span,
            digest=text_digest(canonical),
        )
    )


def _add_references(
    builder: _TextBuilder, draft: _SectionDraft, element: ET.Element
) -> None:
    for bibl in element.iter(_q("biblStruct")):
        text = _normalize(bibl)
        if not text:
            continue
        span = builder.add(text)
        draft.references.append(
            Reference(
                index=len(draft.references),
                label=bibl.get(_XML_ID) or "",
                text=text,
                offset=span,
                digest=text_digest(text),
            )
        )
