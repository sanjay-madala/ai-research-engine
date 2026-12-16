from __future__ import annotations

from pathlib import Path

import pytest

from app.domain.types import RightsDecision, RightsUse
from app.ingest.adapter import Adapter
from app.ingest.corpus import FixtureCorpus, UnknownSourceError, compute_source_digest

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


def test_adapters_carry_the_source_rights_matrix() -> None:
    corpus = _corpus()

    records = corpus.adapter_for("hf_seed").rights_for("any-artefact-id")
    decisions = {record.use: record.decision for record in records}

    assert decisions[RightsUse.METADATA_INDEXING] is RightsDecision.ALLOWED
    assert decisions[RightsUse.LOCAL_STORAGE] is RightsDecision.ALLOWED
    assert decisions[RightsUse.MODEL_PROCESSING] is RightsDecision.ALLOWED
    assert decisions[RightsUse.EXCERPTING] is RightsDecision.ALLOWED
    assert decisions[RightsUse.EXTERNAL_MODEL_TRANSFER] is RightsDecision.UNKNOWN


def test_every_rights_declaration_follows_the_r16_snapshot_policy() -> None:
    corpus = _corpus()
    implied = (
        RightsUse.METADATA_INDEXING,
        RightsUse.LOCAL_STORAGE,
        RightsUse.MODEL_PROCESSING,
        RightsUse.EXCERPTING,
    )
    not_implied = (
        RightsUse.EXECUTION,
        RightsUse.EXTERNAL_MODEL_TRANSFER,
        RightsUse.REDISTRIBUTION,
    )
    declared_sources = [
        source
        for source in corpus.source_names()
        if (corpus.source_root(source) / "rights.json").exists()
    ]

    assert declared_sources
    for source in declared_sources:
        matrix = corpus.rights_matrix(source)
        for use in implied:
            assert matrix.decision(source, use) is RightsDecision.ALLOWED, (source, use)
        for use in not_implied:
            assert matrix.decision(source, use) is RightsDecision.UNKNOWN, (source, use)
        for record in matrix.records(source):
            assert "synthetic fixture terms" in record.basis, (source, record.use)


def test_manual_source_has_no_static_rights_matrix() -> None:
    corpus = _corpus()

    assert corpus.rights_matrix("manual").records("manual") == ()


async def test_openalex_adapter_uses_the_recorded_query() -> None:
    adapter = _corpus().adapter_for("openalex")

    await adapter.discover()

    assert adapter.last_retrieval().query == "sparse routing"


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


def test_source_digest_is_sensitive_to_file_names(tmp_path: Path) -> None:
    (tmp_path / "a.json").write_text("same bytes")
    before = compute_source_digest(tmp_path)

    (tmp_path / "a.json").rename(tmp_path / "b.json")

    assert compute_source_digest(tmp_path) != before
