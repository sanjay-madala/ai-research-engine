from __future__ import annotations

import hashlib
import io

import pytest
from pdfminer.pdfexceptions import PDFException
from pypdf import PdfReader, PdfWriter
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas

from app.extract.parser import ParsedDocument
from app.parsing import pdf as pdf_module
from app.parsing.pdf import PdfTextParser, _locate_table


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _draw_grid(
    pdf: canvas.Canvas,
    x0: float,
    table_top: float,
    col_widths: tuple[int, ...],
    row_height: int,
    rows: tuple[tuple[str, ...], ...],
) -> None:
    total_width = sum(col_widths)
    for row_index, row in enumerate(rows):
        y_row = table_top - row_index * row_height
        pdf.line(x0, y_row, x0 + total_width, y_row)
        for column, cell in enumerate(row):
            cx = x0 + sum(col_widths[:column])
            pdf.drawString(cx + 3, y_row - 12, cell)
            pdf.line(cx, y_row, cx, y_row - row_height)
    pdf.line(x0 + total_width, table_top, x0 + total_width, table_top - len(rows) * row_height)
    pdf.line(x0, table_top - len(rows) * row_height, x0 + total_width, table_top - len(rows) * row_height)


TABLE_ROWS = (("Dataset", "Accuracy"), ("ImageNet", "81.2"), ("CIFAR-10", "92.4"))


def _draw_pdf() -> bytes:
    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=letter, invariant=1)
    height = letter[1]

    pdf.setFont("Helvetica-Bold", 16)
    pdf.drawString(72, height - 72, "A Study of Gated Encoders")

    left_x, right_x = 72, 330

    y = height - 120
    pdf.setFont("Helvetica-Bold", 12)
    pdf.drawString(left_x, y, "1 Introduction")
    y -= 20
    pdf.setFont("Helvetica", 10)
    for line in (
        "We observe that gated encoders improve accuracy",
        "by three points on the benchmark.",
        "See references below for details",
        "THE GATED MODEL WINS ON EVERY DATASET WE TRIED",
        "2020 was a good year",
    ):
        pdf.drawString(left_x, y, line)
        y -= 14

    y -= 8
    pdf.setFont("Helvetica-Bold", 12)
    pdf.drawString(left_x, y, "2 Method")
    y -= 20
    pdf.setFont("Helvetica", 10)
    for line in (
        "The model has two parts: a gate and an encoder.",
        "The gate selects tokens before encoding.",
    ):
        pdf.drawString(left_x, y, line)
        y -= 14

    y -= 8
    pdf.setFont("Helvetica-Bold", 12)
    pdf.drawString(left_x, y, "2.1 Gate design")
    y -= 20
    pdf.setFont("Helvetica", 10)
    pdf.drawString(left_x, y, "We use one linear gate.")

    ry = height - 120
    pdf.setFont("Helvetica-Bold", 12)
    pdf.drawString(right_x, ry, "3 Results")
    ry -= 20
    pdf.setFont("Helvetica", 10)
    pdf.drawString(right_x, ry, "The gated model wins on every dataset we tried.")
    ry -= 20
    pdf.drawString(right_x, ry, "L = sum_i (y_i - yhat_i)^2 (1)")

    ry -= 24
    _draw_grid(pdf, right_x, ry, (90, 70), 16, TABLE_ROWS)

    ry = ry - len(TABLE_ROWS) * 16 - 24
    pdf.setFont("Helvetica-Bold", 12)
    pdf.drawString(right_x, ry, "References")
    ry -= 18
    pdf.setFont("Helvetica", 10)
    for line in (
        "[1] Doe et al. A paper. 2020.",
        "[2] Roe et al. Another paper. 2021.",
        "[3] Smith, J. Accuracy = 90 (2020)",
    ):
        pdf.drawString(right_x, ry, line)
        ry -= 14

    pdf.showPage()
    pdf.setFont("Helvetica-Bold", 12)
    pdf.drawString(72, height - 72, "Appendix A: Extra results")
    pdf.setFont("Helvetica", 10)
    pdf.drawString(72, height - 96, "We assume the data are independent.")
    pdf.showPage()
    pdf.save()
    return buffer.getvalue()


def _draw_multipage_table_pdf() -> bytes:
    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=letter, invariant=1)
    height = letter[1]

    pdf.setFont("Helvetica-Bold", 12)
    pdf.drawString(72, height - 72, "1 Introduction")
    pdf.setFont("Helvetica", 10)
    pdf.drawString(72, height - 96, "First page text only.")

    pdf.showPage()
    pdf.setFont("Helvetica-Bold", 12)
    pdf.drawString(72, height - 72, "2 Results")
    _draw_grid(
        pdf, 72, height - 110, (100, 80), 16, (("Metric", "Value"), ("Accuracy", "0.42"))
    )
    pdf.showPage()
    pdf.save()
    return buffer.getvalue()


def _encrypted(pdf_bytes: bytes, password: str) -> bytes:
    reader = PdfReader(io.BytesIO(pdf_bytes))
    writer = PdfWriter()
    for page in reader.pages:
        writer.add_page(page)
    writer.encrypt(password)
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


@pytest.fixture(scope="module")
def sample_pdf() -> bytes:
    return _draw_pdf()


def _parse(content: bytes) -> ParsedDocument:
    return PdfTextParser().parse("version-1", content)


def _assert_every_offset_resolves(doc: ParsedDocument) -> None:
    for section in doc.sections:
        heading = section.heading
        assert doc.text[heading.offset.start : heading.offset.end] == heading.text
        assert heading.digest == _sha(heading.text)
        for paragraph in section.paragraphs:
            assert doc.text[paragraph.offset.start : paragraph.offset.end] == paragraph.text
            assert paragraph.digest == _sha(paragraph.text)
        for equation in section.equations:
            assert doc.text[equation.offset.start : equation.offset.end] == equation.text
            assert equation.digest == _sha(equation.text)
        for reference in section.references:
            assert doc.text[reference.offset.start : reference.offset.end] == reference.text
            assert reference.digest == _sha(reference.text)
        for table in section.tables:
            fragment = doc.text[table.offset.start : table.offset.end]
            assert fragment
            assert table.digest == _sha(fragment)


def test_retained_text_follows_the_pdf_reading_order(sample_pdf: bytes) -> None:
    doc = _parse(sample_pdf)
    assert doc.version_id == "version-1"
    assert doc.source_format == "pdf"
    assert doc.schema_version.startswith("document-representation/")
    assert doc.parser_version.startswith("pdf-")
    assert doc.digest == _sha(doc.text)
    order = [
        doc.text.index(marker)
        for marker in (
            "A Study of Gated Encoders",
            "1 Introduction",
            "2 Method",
            "3 Results",
            "References",
            "Appendix A: Extra results",
        )
    ]
    assert order == sorted(order)
    assert doc.text.index("1 Introduction") < doc.text.index("3 Results")


def test_generated_pdf_fixture_is_byte_deterministic() -> None:
    assert _draw_pdf() == _draw_pdf()


def test_numbered_headings_become_sections(sample_pdf: bytes) -> None:
    doc = _parse(sample_pdf)
    assert [section.heading.text for section in doc.sections] == [
        "A Study of Gated Encoders",
        "1 Introduction",
        "2 Method",
        "2.1 Gate design",
        "3 Results",
        "References",
        "Appendix A: Extra results",
    ]
    assert [section.heading.level for section in doc.sections] == [1, 1, 1, 2, 1, 1, 1]


def test_heading_heuristics_ignore_body_prose(sample_pdf: bytes) -> None:
    doc = _parse(sample_pdf)
    headings = [section.heading.text for section in doc.sections]
    assert not any("See references" in heading for heading in headings)
    assert not any(heading.startswith("2020") for heading in headings)
    assert not any(heading.isupper() and len(heading.split()) > 6 for heading in headings)
    assert any("See references below for details" in p.text for p in doc.paragraphs)
    assert any("2020 was a good year" in p.text for p in doc.paragraphs)
    assert [s.heading.text for s in doc.appendix_sections] == ["Appendix A: Extra results"]


def test_paragraphs_keep_offsets_into_the_retained_text(sample_pdf: bytes) -> None:
    doc = _parse(sample_pdf)
    introduction = doc.sections[1]
    assert introduction.paragraphs[0].text.startswith(
        "We observe that gated encoders improve accuracy\nby three points on the benchmark."
    )


def test_table_from_pdfplumber_has_header_rows_and_a_resolving_offset(sample_pdf: bytes) -> None:
    doc = _parse(sample_pdf)
    assert len(doc.tables) == 1
    table = doc.tables[0]
    assert table.header == ("Dataset", "Accuracy")
    assert table.rows == (("ImageNet", "81.2"), ("CIFAR-10", "92.4"))
    assert table.column_index("accuracy") == 1
    assert table.column(1) == ("81.2", "92.4")
    expected = "Dataset Accuracy\nImageNet 81.2\nCIFAR-10 92.4"
    assert doc.text[table.offset.start : table.offset.end] == expected
    assert table.digest == _sha(expected)


def test_table_spanning_two_pages_keeps_its_second_page_offset() -> None:
    doc = _parse(_draw_multipage_table_pdf())
    assert len(doc.tables) == 1
    table = doc.tables[0]
    assert table.header == ("Metric", "Value")
    assert table.rows == (("Accuracy", "0.42"),)
    assert doc.text.index("2 Results") < table.offset.start
    fragment = doc.text[table.offset.start : table.offset.end]
    assert fragment.startswith("Metric Value")
    assert fragment.endswith("0.42")


def test_table_cells_match_across_whitespace_differences() -> None:
    page_text = "CIFAR\n10 92.4"
    span = _locate_table(page_text, [("CIFAR 10", "92.4")])
    assert span == (0, len(page_text))


def test_table_cells_missing_from_the_text_are_rejected() -> None:
    assert (
        _locate_table(
            "Dataset Accuracy\nImageNet 81.2",
            [("Dataset", "Accuracy"), ("ImageNet", "99.9")],
        )
        is None
    )


def test_table_text_is_not_repeated_as_paragraphs(sample_pdf: bytes) -> None:
    doc = _parse(sample_pdf)
    paragraph_texts = [paragraph.text for paragraph in doc.paragraphs]
    assert not any("ImageNet" in text for text in paragraph_texts)


def test_equation_line_is_detected(sample_pdf: bytes) -> None:
    doc = _parse(sample_pdf)
    assert len(doc.equations) == 1
    equation = doc.equations[0]
    assert equation.text == "L = sum_i (y_i - yhat_i)^2 (1)"
    assert equation.digest == _sha(equation.text)


def test_reference_entries_ending_in_a_year_are_not_equations(sample_pdf: bytes) -> None:
    doc = _parse(sample_pdf)
    assert [reference.label for reference in doc.references] == ["[1]", "[2]", "[3]"]
    assert "Doe et al." in doc.references[0].text
    assert "Roe et al." in doc.references[1].text
    assert "Smith, J. Accuracy = 90 (2020)" in doc.references[2].text
    assert not any("Smith" in equation.text for equation in doc.equations)


def test_appendix_sections_are_flagged(sample_pdf: bytes) -> None:
    doc = _parse(sample_pdf)
    assert [section.heading.text for section in doc.appendix_sections] == [
        "Appendix A: Extra results"
    ]


def test_every_element_offset_resolves_and_digests_match(sample_pdf: bytes) -> None:
    _assert_every_offset_resolves(_parse(sample_pdf))


def test_encrypted_pdf_fails_with_a_clear_error(sample_pdf: bytes) -> None:
    with pytest.raises(ValueError, match="encrypted"):
        _parse(_encrypted(sample_pdf, "secret"))


def test_encrypted_pdf_with_an_empty_password_still_parses(sample_pdf: bytes) -> None:
    doc = _parse(_encrypted(sample_pdf, ""))
    assert "A Study of Gated Encoders" in doc.text


def test_empty_pdf_fails_with_a_clear_error() -> None:
    with pytest.raises(ValueError, match="empty"):
        _parse(b"")


def test_pdf_without_pages_fails_with_a_clear_error() -> None:
    buffer = io.BytesIO()
    PdfWriter().write(buffer)
    with pytest.raises(ValueError, match="empty"):
        _parse(buffer.getvalue())


def test_non_pdf_bytes_fail_with_a_clear_error() -> None:
    with pytest.raises(ValueError, match="PDF"):
        _parse(b"this is not a pdf document")


def test_unsupported_content_type_is_rejected(sample_pdf: bytes) -> None:
    with pytest.raises(ValueError, match="content type"):
        PdfTextParser().parse("version-1", sample_pdf, "text/markdown")


def test_pdfplumber_failure_is_a_clear_parser_error(
    monkeypatch: pytest.MonkeyPatch, sample_pdf: bytes
) -> None:
    def fail(*args: object, **kwargs: object) -> None:
        raise PDFException("broken cross-reference table")

    monkeypatch.setattr(pdf_module.pdfplumber, "open", fail)
    with pytest.raises(ValueError, match="tables"):
        _parse(sample_pdf)


def test_page_without_text_yields_an_explicit_empty_section() -> None:
    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=letter, invariant=1)
    pdf.showPage()
    pdf.save()
    doc = _parse(buffer.getvalue())
    assert doc.text == ""
    assert len(doc.sections) == 1
    assert doc.sections[0].heading.text == ""
    assert doc.sections[0].paragraphs == ()
    assert doc.tables == ()
    assert doc.equations == ()
    assert doc.references == ()


def test_page_with_graphics_but_no_text_yields_an_explicit_empty_section() -> None:
    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=letter, invariant=1)
    pdf.rect(72, 72, 200, 200, fill=1)
    pdf.showPage()
    pdf.save()
    doc = _parse(buffer.getvalue())
    assert doc.text == ""
    assert len(doc.sections) == 1
    assert doc.sections[0].paragraphs == ()
