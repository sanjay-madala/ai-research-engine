from __future__ import annotations

from pathlib import Path

import pytest

from app.ingest.adapter import Adapter
from app.ingest.corpus import FixtureCorpus, UnknownSourceError

FIXTURE_ROOT = Path(__file__).resolve().parents[1] / "fixtures" / "corpus"


def _corpus() -> FixtureCorpus:
    return FixtureCorpus(FIXTURE_ROOT)


def test_manifest_pins_all_six_sources() -> None:
    corpus = _corpus()

    assert corpus.source_names() == (
        "arxiv",
        "code_data",
        "hf_seed",
        "manual",
        "openalex",
        "openreview",
    )


def test_recorded_payloads_match_the_manifest_digests() -> None:
    _corpus().verify()


def test_every_source_yields_a_structural_adapter() -> None:
    corpus = _corpus()

    expected = {
        "hf_seed": "IN-01",
        "openreview": "IN-02",
        "arxiv": "IN-03",
        "openalex": "IN-04",
        "code_data": "IN-05",
        "manual": "IN-06",
    }
    for source, source_id in expected.items():
        adapter = corpus.adapter_for(source)
        assert isinstance(adapter, Adapter)
        assert adapter.source_id == source_id


def test_unknown_source_is_reported() -> None:
    corpus = _corpus()

    with pytest.raises(UnknownSourceError):
        corpus.adapter_for("scopus")
    with pytest.raises(UnknownSourceError):
        corpus.manifest_digest("scopus")


def test_manifest_digest_is_the_source_digest() -> None:
    corpus = _corpus()

    assert corpus.manifest_digest("hf_seed") == corpus.entry("hf_seed").manifest_digest
    assert len(corpus.manifest_digest("hf_seed")) == 64
