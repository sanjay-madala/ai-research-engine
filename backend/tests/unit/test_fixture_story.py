from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from app.domain.types import DecisionCategory
from app.ingest.corpus import FixtureRecord, StratifiedFixture, load_stratified_fixture

BACKEND = Path(__file__).resolve().parents[2]
FIXTURE_PATH = BACKEND / "tests" / "fixtures" / "corpus" / "stratified_fixture.json"
SCRIPT = BACKEND / "scripts" / "build_fixture.py"


@pytest.fixture(scope="module")
def fixture() -> StratifiedFixture:
    return load_stratified_fixture(FIXTURE_PATH)


def _build(tmp_path: Path, seed: int | None = None) -> Path:
    out = tmp_path / f"fixture-{seed if seed is not None else 'default'}.json"
    args = [sys.executable, str(SCRIPT), "--out", str(out)]
    if seed is not None:
        args += ["--seed", str(seed)]
    subprocess.run(args, check=True, cwd=BACKEND, capture_output=True)
    return out


def test_exactly_25_records(fixture: StratifiedFixture) -> None:
    assert fixture.record_count == len(fixture.records) == 25


def test_record_and_forum_ids_are_unique(fixture: StratifiedFixture) -> None:
    record_ids = [record.record_id for record in fixture.records]
    forum_ids = [record.forum_id for record in fixture.records]

    assert len(set(record_ids)) == len(record_ids)
    assert len(set(forum_ids)) == len(forum_ids)


def test_spans_years_and_domains(fixture: StratifiedFixture) -> None:
    assert {record.year for record in fixture.records} == set(range(2018, 2027))
    assert len({record.domain for record in fixture.records}) == 8


def test_decision_mix_includes_withdrawn_desk_rejected_and_accepted(
    fixture: StratifiedFixture,
) -> None:
    decisions = [record.decision for record in fixture.records]

    assert decisions.count(DecisionCategory.WITHDRAWAL) >= 2
    assert decisions.count(DecisionCategory.DESK_REJECTION) >= 1
    assert decisions.count(DecisionCategory.ACCEPTANCE) >= 1


def test_has_a_paper_without_code(fixture: StratifiedFixture) -> None:
    assert any(not record.has_code for record in fixture.records)


def test_has_a_rejection_with_missing_review(fixture: StratifiedFixture) -> None:
    assert any(
        record.decision is DecisionCategory.PEER_REVIEWED_REJECTION and not record.reviews
        for record in fixture.records
    )


def test_has_a_contradictory_review_pair(fixture: StratifiedFixture) -> None:
    def pair_inside_one_record(record: FixtureRecord) -> bool:
        stances: dict[str, set[str]] = {}
        for review in record.reviews:
            stances.setdefault(review.claim, set()).add(review.stance)
        return any({"positive", "negative"} <= found for found in stances.values())

    assert any(pair_inside_one_record(record) for record in fixture.records)


def test_has_a_multi_revision_version_family(fixture: StratifiedFixture) -> None:
    multi = [record for record in fixture.records if len(record.versions) > 1]

    assert multi
    for record in fixture.records:
        assert len(set(record.versions)) == len(record.versions)


def test_has_an_unreadable_table_case(fixture: StratifiedFixture) -> None:
    assert any(record.table_status == "unreadable" for record in fixture.records)


def test_has_a_conflicting_numbers_case(fixture: StratifiedFixture) -> None:
    assert any(record.numbers_status == "conflicting" for record in fixture.records)


def test_two_independent_prng_streams_are_recorded(fixture: StratifiedFixture) -> None:
    assert set(fixture.streams) == {"selection", "detail"}
    assert fixture.streams["selection"] != fixture.streams["detail"]


def test_committed_fixture_is_regenerable_from_its_seed(tmp_path: Path) -> None:
    rebuilt = _build(tmp_path)

    assert rebuilt.read_bytes() == FIXTURE_PATH.read_bytes()
    assert load_stratified_fixture(rebuilt).record_count == 25


def test_a_different_seed_changes_the_selection(tmp_path: Path) -> None:
    other = _build(tmp_path, seed=7)

    assert other.read_bytes() != FIXTURE_PATH.read_bytes()
    assert load_stratified_fixture(other).record_count == 25
