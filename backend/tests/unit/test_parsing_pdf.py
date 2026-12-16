from __future__ import annotations

import hashlib
import io

import pytest
from pypdf import PdfReader, PdfWriter
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas

from app.extract.parser import ParsedDocument
from app.parsing.pdf import PdfTextParser


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _draw_pdf() -> bytes:
    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=letter)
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
    table_top = ry
    col_widths = (90, 70)
    row_height = 16
    rows = (("Dataset", "Accuracy"), ("ImageNet", "81.2"), ("CIFAR-10", "92.4"))
    x0 = right_x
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

    ry = table_top - len(rows) * row_height - 24
    pdf.setFont("Helvetica-Bold", 12)
    pdf.drawString(right_x, ry, "References")
    ry -= 18
    pdf.setFont("Helvetica", 10)
    for line in ("[1] Doe et al. A paper. 2020.", "[2] Roe et al. Another paper. 2021."):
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


def _encrypted(pdf_bytes: bytes) -> bytes:
    reader = PdfReader(io.BytesIO(pdf_bytes))
    writer = PdfWriter()
    for page in reader.pages:
        writer.add_page(page)
    writer.encrypt("secret")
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


def test_paragraphs_keep_offsets_into_the_retained_text(sample_pdf: bytes) -> None:
    doc = _parse(sample_pdf)
    introduction = doc.sections[1]
    assert [paragraph.text for paragraph in introduction.paragraphs] == [
        "We observe that gated encoders improve accuracy\nby three points on the benchmark."
    ]


def test_table_from_pdfplumber_has_header_rows_and_a_resolving_offset(sample_pdf: bytes) -> None:
    doc = _parse(sample_pdf)
    assert len(doc.tables) == 1
    table = doc.tables[0]
    assert table.header == ("Dataset", "Accuracy")
    assert table.rows == (("ImageNet", "81.2"), ("CIFAR-10", "92.4"))
    assert table.column_index("accuracy") == 1
    assert table.column(1) == ("81.2", "92.4")
    fragment = doc.text[table.offset.start : table.offset.end]
    assert "Dataset" in fragment
    assert "92.4" in fragment
    assert table.digest == _sha(fragment)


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


def test_references_section_labels_its_entries(sample_pdf: bytes) -> None:
    doc = _parse(sample_pdf)
    assert [reference.label for reference in doc.references] == ["[1]", "[2]"]
    assert "Doe et al." in doc.references[0].text
    assert "Roe et al." in doc.references[1].text


def test_appendix_sections_are_flagged(sample_pdf: bytes) -> None:
    doc = _parse(sample_pdf)
    assert [section.heading.text for section in doc.appendix_sections] == [
        "Appendix A: Extra results"
    ]


def test_every_element_offset_resolves_and_digests_match(sample_pdf: bytes) -> None:
    _assert_every_offset_resolves(_parse(sample_pdf))


def test_encrypted_pdf_fails_with_a_clear_error(sample_pdf: bytes) -> None:
    with pytest.raises(ValueError, match="encrypted"):
        _parse(_encrypted(sample_pdf))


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


def test_page_without_text_yields_an_explicit_empty_section() -> None:
    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=letter)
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
