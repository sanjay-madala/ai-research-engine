from __future__ import annotations

import uuid
from datetime import UTC, datetime

from app.lineage.families import FamilyRegistry

NOW = datetime(2026, 12, 16, tzinfo=UTC)


def test_merge_is_reversible_and_logs_split_history() -> None:
    registry = FamilyRegistry()
    family = uuid.uuid4()
    left, right = uuid.uuid4(), uuid.uuid4()
    registry.merge(family, left, right, actor="curator", reason="shared arXiv base", timestamp=NOW)
    assert registry.family_of(left) == registry.family_of(right) == family

    registry.split(family, right, actor="curator", reason="wrong merge", timestamp=NOW)
    assert registry.family_of(left) == family
    assert registry.family_of(right) is None

    history = registry.history(family)
    assert [event.action for event in history] == ["merge", "split"]
    assert history[1].reason == "wrong merge"
    assert history[1].members == (right,)


def test_split_restores_prior_family_membership() -> None:
    registry = FamilyRegistry()
    old_family, new_family = uuid.uuid4(), uuid.uuid4()
    member = uuid.uuid4()
    registry.merge(old_family, member, uuid.uuid4(), actor="curator", reason="first", timestamp=NOW)
    registry.merge(new_family, member, uuid.uuid4(), actor="curator", reason="second", timestamp=NOW)
    assert registry.family_of(member) == new_family

    registry.split(new_family, member, actor="curator", reason="undo second", timestamp=NOW)
    assert registry.family_of(member) == old_family


def test_merging_keeps_one_family_for_every_member() -> None:
    registry = FamilyRegistry()
    family = uuid.uuid4()
    members = [uuid.uuid4() for _ in range(3)]
    for member in members[1:]:
        registry.merge(family, members[0], member, actor="curator", reason="same", timestamp=NOW)
    assert {registry.family_of(member) for member in members} == {family}


def test_stacked_merges_unwind_one_split_at_a_time() -> None:
    registry = FamilyRegistry()
    original_family, merged_family = uuid.uuid4(), uuid.uuid4()
    member = uuid.uuid4()
    registry.merge(
        original_family, member, uuid.uuid4(), actor="curator", reason="original", timestamp=NOW
    )
    registry.merge(
        merged_family, member, uuid.uuid4(), actor="curator", reason="first merge", timestamp=NOW
    )
    registry.merge(
        merged_family, member, uuid.uuid4(), actor="curator", reason="second merge", timestamp=NOW
    )
    registry.split(merged_family, member, actor="curator", reason="undo second", timestamp=NOW)
    assert registry.family_of(member) == merged_family
    registry.split(merged_family, member, actor="curator", reason="undo first", timestamp=NOW)
    assert registry.family_of(member) == original_family
