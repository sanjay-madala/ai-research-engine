from __future__ import annotations

import hashlib
from pathlib import Path

import httpx
import pytest
import respx

from app.extract.parser import ParsedDocument
from app.parsing.base import ParserUnavailable
from app.parsing.grobid import GrobidParser

PDF_BYTES = b"%PDF-1.7\nrequest payload for the mocked GROBID call\n"
ENDPOINT = "http://grobid.test/api/processFulltextDocument"
TEI_FIXTURE = (
    Path(__file__).resolve().parents[1] / "fixtures" / "parsing" / "grobid_sample.tei.xml"
)

TABLE_WITHOUT_HEADER_TEI = """\
<TEI xmlns="http://www.tei-c.org/ns/1.0">
  <text>
    <body>
      <div>
        <head>1 Results</head>
        <p>Results text.</p>
        <figure type="table">
          <table>
            <row><cell>Dataset</cell><cell>Accuracy</cell></row>
            <row><cell>ImageNet</cell><cell>81.2</cell></row>
          </table>
        </figure>
      </div>
    </body>
  </text>
</TEI>
"""


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@pytest.fixture(scope="module")
def tei_xml() -> str:
    return TEI_FIXTURE.read_text(encoding="utf-8")


@respx.mock
def test_grobid_parses_tei_into_the_document_representation(
    monkeypatch: pytest.MonkeyPatch, tei_xml: str
) -> None:
    monkeypatch.setenv("GROBID_URL", "http://grobid.test")
    route = respx.post(ENDPOINT).mock(return_value=httpx.Response(200, text=tei_xml))
    doc = GrobidParser().parse("version-1", PDF_BYTES)
    assert route.called
    assert doc.version_id == "version-1"
    assert doc.source_format == "pdf"
    assert doc.parser_version.startswith("grobid")
    assert [section.heading.text for section in doc.sections] == [
        "1 Introduction",
        "2 Method",
        "2.1 Gate design",
        "3 Results",
        "Appendix A: Extra results",
        "References",
    ]
    assert [section.heading.level for section in doc.sections] == [1, 1, 2, 1, 1, 1]
    assert [paragraph.text for paragraph in doc.sections[0].paragraphs] == [
        "We revisit gated encoders. Previous work [1] studied them."
    ]
    assert [equation.text for equation in doc.equations] == ["g(x) = sigmoid(W x + b)"]
    results = doc.sections[3]
    assert any("loss = -log p(y | x)" in p.text for p in results.paragraphs)
    assert any("Numbers are synthetic." in p.text for p in results.paragraphs)
    table = doc.tables[0]
    assert table.header == ("Dataset", "Accuracy")
    assert table.rows == (("ImageNet", "81.2"), ("CIFAR-10", "92.4"))
    fragment = doc.text[table.offset.start : table.offset.end]
    assert fragment.startswith("Table 1\nAccuracy of the gated model.")
    assert [reference.label for reference in doc.references] == ["b0", "b1"]
    assert "A paper" in doc.references[0].text
    assert [section.heading.text for section in doc.appendix_sections] == [
        "Appendix A: Extra results"
    ]


@respx.mock
def test_grobid_every_offset_resolves_and_digests_match(
    monkeypatch: pytest.MonkeyPatch, tei_xml: str
) -> None:
    monkeypatch.setenv("GROBID_URL", "http://grobid.test")
    respx.post(ENDPOINT).mock(return_value=httpx.Response(200, text=tei_xml))
    doc: ParsedDocument = GrobidParser().parse("version-1", PDF_BYTES)
    assert doc.digest == _sha(doc.text)
    assert doc.text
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


@respx.mock
def test_figure_wrapped_grobid_table_is_parsed(monkeypatch: pytest.MonkeyPatch) -> None:
    tei = """\
<TEI xmlns="http://www.tei-c.org/ns/1.0">
  <text>
    <body>
      <div>
        <head>3 Results</head>
        <p>Results text.</p>
        <figure type="table">
          <head>Table 2</head>
          <figDesc>Held-out accuracy.</figDesc>
          <table>
            <row role="head"><cell>Split</cell><cell>Accuracy</cell></row>
            <row><cell>test</cell><cell>77.5</cell></row>
          </table>
        </figure>
      </div>
    </body>
  </text>
</TEI>
"""
    monkeypatch.setenv("GROBID_URL", "http://grobid.test")
    respx.post(ENDPOINT).mock(return_value=httpx.Response(200, text=tei))
    doc = GrobidParser().parse("version-1", PDF_BYTES)
    assert len(doc.tables) == 1
    table = doc.tables[0]
    assert table.header == ("Split", "Accuracy")
    assert table.rows == (("test", "77.5"),)
    fragment = doc.text[table.offset.start : table.offset.end]
    assert fragment.startswith("Table 2\nHeld-out accuracy.")
    assert "test | 77.5" in fragment


@respx.mock
def test_table_without_a_header_role_uses_the_first_row(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GROBID_URL", "http://grobid.test")
    respx.post(ENDPOINT).mock(return_value=httpx.Response(200, text=TABLE_WITHOUT_HEADER_TEI))
    doc = GrobidParser().parse("version-1", PDF_BYTES)
    table = doc.tables[0]
    assert table.header == ("Dataset", "Accuracy")
    assert table.rows == (("ImageNet", "81.2"),)


@respx.mock
def test_grobid_posts_the_pdf_as_multipart(
    monkeypatch: pytest.MonkeyPatch, tei_xml: str
) -> None:
    monkeypatch.setenv("GROBID_URL", "http://grobid.test/")
    route = respx.post(ENDPOINT).mock(return_value=httpx.Response(200, text=tei_xml))
    GrobidParser().parse("version-1", PDF_BYTES)
    request = route.calls[0].request
    assert request.method == "POST"
    assert request.headers["content-type"].startswith("multipart/form-data")
    assert PDF_BYTES in request.content


def test_grobid_url_must_be_configured(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GROBID_URL", raising=False)
    with pytest.raises(ParserUnavailable, match="GROBID_URL"):
        GrobidParser().parse("version-1", PDF_BYTES)


@respx.mock
def test_unreachable_grobid_raises_parser_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GROBID_URL", "http://grobid.test")
    respx.post(ENDPOINT).mock(side_effect=httpx.ConnectError("connection refused"))
    with pytest.raises(ParserUnavailable, match="unreachable"):
        GrobidParser().parse("version-1", PDF_BYTES)


@respx.mock
def test_grobid_http_error_raises_parser_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GROBID_URL", "http://grobid.test")
    respx.post(ENDPOINT).mock(return_value=httpx.Response(503, text="busy"))
    with pytest.raises(ParserUnavailable, match="503"):
        GrobidParser().parse("version-1", PDF_BYTES)


@respx.mock
def test_invalid_tei_is_a_clear_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GROBID_URL", "http://grobid.test")
    respx.post(ENDPOINT).mock(return_value=httpx.Response(200, text="<not-tei"))
    with pytest.raises(ValueError, match="TEI"):
        GrobidParser().parse("version-1", PDF_BYTES)


@respx.mock
def test_empty_tei_response_is_a_clear_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GROBID_URL", "http://grobid.test")
    respx.post(ENDPOINT).mock(return_value=httpx.Response(200, text=""))
    with pytest.raises(ValueError, match="empty TEI"):
        GrobidParser().parse("version-1", PDF_BYTES)


@respx.mock
def test_tei_without_a_body_is_a_clear_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GROBID_URL", "http://grobid.test")
    tei = '<TEI xmlns="http://www.tei-c.org/ns/1.0"><teiHeader /></TEI>'
    respx.post(ENDPOINT).mock(return_value=httpx.Response(200, text=tei))
    with pytest.raises(ValueError, match="body"):
        GrobidParser().parse("version-1", PDF_BYTES)
