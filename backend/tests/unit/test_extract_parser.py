from __future__ import annotations

import hashlib

import pytest

from app.extract.parser import FixtureTextParser, ParsedDocument, UnsupportedFormat, text_digest

MD = """# A Study of Things

We observe that the method improves accuracy by 3 pp on ImageNet.

## 2 Method

The model has two parts. We propose a gated encoder.

| Dataset | Accuracy |
|---|---|
| ImageNet | 81.2 |
| CIFAR-10 | 92.4 |

$$
L = \\sum_i (y_i - \\hat{y}_i)^2
$$

## References

[1] Doe et al. A paper. 2020.

## Appendix A: Extra results

We assume the data are i.i.d.
"""


def _parse(md: str = MD) -> ParsedDocument:
    return FixtureTextParser().parse(version_id="version-1", content=md)


def test_paragraph_offsets_resolve_against_the_exact_source_text() -> None:
    doc = _parse()
    assert doc.paragraphs
    for paragraph in doc.paragraphs:
        assert doc.text[paragraph.offset.start : paragraph.offset.end] == paragraph.text
        assert paragraph.digest == hashlib.sha256(paragraph.text.encode()).hexdigest()


def test_sections_tables_equations_and_references_are_represented() -> None:
    doc = _parse()
    assert [s.heading.text for s in doc.sections] == [
        "A Study of Things",
        "2 Method",
        "References",
        "Appendix A: Extra results",
    ]
    method = doc.sections[1]
    assert len(method.tables) == 1
    table = method.tables[0]
    assert table.header == ("Dataset", "Accuracy")
    assert table.rows == (("ImageNet", "81.2"), ("CIFAR-10", "92.4"))
    assert table.column_index("accuracy") == 1
    assert table.column(1) == ("81.2", "92.4")
    assert len(method.equations) == 1
    assert "sum_i" in method.equations[0].text
    references = doc.sections[2].references
    assert references[0].label == "[1]"
    assert "Doe et al." in references[0].text


def test_appendix_sections_are_flagged() -> None:
    doc = _parse()
    assert [s.heading.text for s in doc.appendix_sections] == ["Appendix A: Extra results"]


def test_every_element_carries_a_text_digest() -> None:
    doc = _parse()
    digests = [s.heading.digest for s in doc.sections]
    digests += [p.digest for p in doc.paragraphs]
    digests += [t.digest for s in doc.sections for t in s.tables]
    digests += [e.digest for s in doc.sections for e in s.equations]
    digests += [r.digest for s in doc.sections for r in s.references]
    assert all(len(d) == 64 for d in digests)


def test_representation_is_versioned() -> None:
    doc = _parse()
    assert doc.version_id == "version-1"
    assert doc.schema_version.startswith("document-representation/")
    assert doc.parser_version.startswith("fixture-text/")
    assert doc.digest == hashlib.sha256(MD.encode()).hexdigest()


def test_plain_text_without_headings_is_one_preamble_section() -> None:
    doc = FixtureTextParser().parse("v1", "Just a sentence.\n\nAnother one.", "text/plain")
    assert len(doc.sections) == 1
    assert [p.text for p in doc.paragraphs] == ["Just a sentence.", "Another one."]


def test_unsupported_content_type_is_rejected() -> None:
    with pytest.raises(UnsupportedFormat):
        FixtureTextParser().parse("v1", "%PDF-1.4 ...", "application/pdf")


def test_locate_resolves_a_snippet_to_offsets() -> None:
    doc = _parse()
    span = doc.locate("improves accuracy by 3 pp")
    assert span is not None
    assert doc.text[span.start : span.end] == "improves accuracy by 3 pp"
    assert doc.locate("not in the document") is None


def test_table_and_equation_offsets_resolve_to_their_digests() -> None:
    doc = _parse()
    assert doc.tables and doc.equations
    for table in doc.tables:
        assert text_digest(doc.text[table.offset.start : table.offset.end]) == table.digest
    for equation in doc.equations:
        assert text_digest(doc.text[equation.offset.start : equation.offset.end]) == equation.digest


def test_unterminated_equation_environment_is_a_clear_error() -> None:
    with pytest.raises(ValueError):
        FixtureTextParser().parse("v1", "\\begin{equation}\nx = 1\n")
