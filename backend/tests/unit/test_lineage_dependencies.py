from __future__ import annotations

import uuid
from datetime import UTC, datetime

from app.domain.types import (
    Provenance,
    Relation,
    RelationPredicate,
    RelationStatus,
)
from app.lineage.dependencies import propagate_correction, reverse_dependencies

NOW = datetime(2026, 12, 16, tzinfo=UTC)


def _relation(
    subject: uuid.UUID,
    predicate: RelationPredicate,
    obj: uuid.UUID,
    status: RelationStatus = RelationStatus.PROPOSED,
) -> Relation:
    return Relation(
        project_id=uuid.uuid4(),
        actor="curator",
        provenance=Provenance(source="fixture"),
        subject_id=subject,
        predicate=predicate,
        object_id=obj,
        status=status,
    )


def test_direct_dependant_is_reopened() -> None:
    source, dependant = uuid.uuid4(), uuid.uuid4()
    relations = [_relation(dependant, RelationPredicate.DEPENDS_ON, source)]
    report = propagate_correction(relations, {source})
    assert [decision.node_id for decision in report.reopened] == [dependant]
    assert report.reopened[0].depth == 1
    assert report.retained == ()


def test_transitive_traversal_visits_each_node_once() -> None:
    source, middle, leaf = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    relations = [
        _relation(middle, RelationPredicate.DEPENDS_ON, source),
        _relation(leaf, RelationPredicate.DEPENDS_ON, middle),
        _relation(middle, RelationPredicate.DEPENDS_ON, leaf),
    ]
    paths = reverse_dependencies(relations, {source})
    ids = [path.node_id for path in paths]
    assert len(ids) == len(set(ids))
    assert set(ids) == {middle, leaf}
    leaf_path = next(path for path in paths if path.node_id == leaf)
    assert leaf_path.depth == 2


def test_independent_alternative_support_is_retained_at16() -> None:
    source, dependant, independent = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    alternative = _relation(
        independent, RelationPredicate.PROPOSES, dependant, RelationStatus.VERIFIED
    )
    relations = [
        _relation(dependant, RelationPredicate.DEPENDS_ON, source),
        alternative,
    ]
    report = propagate_correction(relations, {source})
    assert report.reopened == ()
    assert [decision.node_id for decision in report.retained] == [dependant]
    assert report.retained[0].alternative_relation_ids == (alternative.id,)


def test_rejected_support_is_not_an_alternative() -> None:
    source, dependant, other = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    relations = [
        _relation(dependant, RelationPredicate.DEPENDS_ON, source),
        _relation(other, RelationPredicate.PROPOSES, dependant, RelationStatus.REJECTED),
    ]
    report = propagate_correction(relations, {source})
    assert [decision.node_id for decision in report.reopened] == [dependant]


def test_unrelated_claims_in_the_same_paper_stay_valid() -> None:
    corrected_table, theorem = uuid.uuid4(), uuid.uuid4()
    dependent_claim = uuid.uuid4()
    relations = [_relation(dependent_claim, RelationPredicate.DEPENDS_ON, corrected_table)]
    report = propagate_correction(relations, {corrected_table})
    assert theorem not in report.affected_ids
    assert [decision.node_id for decision in report.reopened] == [dependent_claim]


def test_enables_direction_propagates_to_the_enabled_node() -> None:
    capability, enabled = uuid.uuid4(), uuid.uuid4()
    relations = [_relation(capability, RelationPredicate.ENABLES, enabled)]
    report = propagate_correction(relations, {capability})
    assert [decision.node_id for decision in report.reopened] == [enabled]


def test_rejected_dependency_relations_do_not_propagate() -> None:
    source, dependant = uuid.uuid4(), uuid.uuid4()
    relations = [
        _relation(dependant, RelationPredicate.DEPENDS_ON, source, RelationStatus.REJECTED)
    ]
    report = propagate_correction(relations, {source})
    assert report.reopened == ()
    assert report.retained == ()


def test_no_dependants_returns_an_empty_report() -> None:
    source = uuid.uuid4()
    report = propagate_correction([], {source})
    assert report.reopened == ()
    assert report.retained == ()
    assert report.changed_ids == (source,)


def test_proposed_support_is_not_an_established_alternative() -> None:
    source, dependant, other = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    relations = [
        _relation(dependant, RelationPredicate.DEPENDS_ON, source),
        _relation(other, RelationPredicate.PROPOSES, dependant),
    ]
    report = propagate_correction(relations, {source})
    assert [decision.node_id for decision in report.reopened] == [dependant]
    assert report.retained == ()
