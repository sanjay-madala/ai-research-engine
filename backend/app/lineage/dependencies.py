"""Reverse-dependency traversal for corrections (spec section 6.3, AT-16).

Correcting a shared source reopens only the claims that depend on it. A
dependant with valid independent alternative support is retained, and an
unrelated claim in the same paper is never touched. Traversal keeps a visited
set so cycles and duplicate paths terminate.
"""

from __future__ import annotations

import uuid
from collections import deque
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from app.domain.types import Relation, RelationPredicate, RelationStatus

# Direction of the dependant edge per predicate:
# object_to_subject: subject depends on object (correcting object affects subject)
# subject_to_object: object depends on subject (correcting subject affects object)
_DEPENDANT_DIRECTION: Mapping[RelationPredicate, str] = {
    RelationPredicate.DEPENDS_ON: "object_to_subject",
    RelationPredicate.DERIVED_FROM: "object_to_subject",
    RelationPredicate.SUPERSEDES: "object_to_subject",
    RelationPredicate.ENABLES: "subject_to_object",
    RelationPredicate.ANSWERS: "subject_to_object",
}

_SUPPORT_PREDICATES = frozenset(
    {
        RelationPredicate.PROPOSES,
        RelationPredicate.REPLICATES,
        RelationPredicate.ADDRESSES,
        RelationPredicate.ANSWERS,
    }
)


@dataclass(frozen=True)
class DependantPath:
    node_id: uuid.UUID
    depth: int
    via_relation_ids: tuple[uuid.UUID, ...]


@dataclass(frozen=True)
class NodeDecision:
    node_id: uuid.UUID
    depth: int
    alternative_relation_ids: tuple[uuid.UUID, ...]
    reason: str


@dataclass(frozen=True)
class StalenessReport:
    changed_ids: tuple[uuid.UUID, ...]
    reopened: tuple[NodeDecision, ...]
    retained: tuple[NodeDecision, ...]

    @property
    def affected_ids(self) -> tuple[uuid.UUID, ...]:
        return tuple(decision.node_id for decision in (*self.reopened, *self.retained))


def _is_live(relation: Relation) -> bool:
    return relation.status != RelationStatus.REJECTED


def reverse_dependencies(
    relations: Sequence[Relation], changed_ids: set[uuid.UUID] | frozenset[uuid.UUID]
) -> tuple[DependantPath, ...]:
    adjacency: dict[uuid.UUID, list[tuple[uuid.UUID, uuid.UUID]]] = {}
    for relation in sorted(relations, key=lambda item: str(item.id)):
        if not _is_live(relation):
            continue
        direction = _DEPENDANT_DIRECTION.get(relation.predicate)
        if direction is None:
            continue
        if direction == "object_to_subject":
            upstream, dependant = relation.object_id, relation.subject_id
        else:
            upstream, dependant = relation.subject_id, relation.object_id
        adjacency.setdefault(upstream, []).append((dependant, relation.id))

    visited: set[uuid.UUID] = set(changed_ids)
    queue: deque[tuple[uuid.UUID, int, tuple[uuid.UUID, ...]]] = deque(
        (seed, 0, ()) for seed in sorted(changed_ids, key=str)
    )
    paths: list[DependantPath] = []
    while queue:
        node, depth, via = queue.popleft()
        for dependant, relation_id in adjacency.get(node, ()):
            if dependant in visited:
                continue
            visited.add(dependant)
            path = (*via, relation_id)
            paths.append(DependantPath(node_id=dependant, depth=depth + 1, via_relation_ids=path))
            queue.append((dependant, depth + 1, path))
    return tuple(paths)


def _independent_alternatives(
    relations: Sequence[Relation], node_id: uuid.UUID, excluded: set[uuid.UUID]
) -> tuple[uuid.UUID, ...]:
    """Established support only: a proposed or disputed link is not an alternative."""
    found = {
        relation.id
        for relation in relations
        if relation.predicate in _SUPPORT_PREDICATES
        and relation.object_id == node_id
        and relation.status == RelationStatus.VERIFIED
        and relation.subject_id not in excluded
    }
    return tuple(sorted(found, key=str))


def propagate_correction(
    relations: Sequence[Relation],
    changed_ids: set[uuid.UUID] | frozenset[uuid.UUID],
) -> StalenessReport:
    paths = reverse_dependencies(relations, changed_ids)
    affected = {path.node_id for path in paths}
    excluded = affected | set(changed_ids)
    reopened: list[NodeDecision] = []
    retained: list[NodeDecision] = []
    for path in paths:
        alternatives = _independent_alternatives(relations, path.node_id, excluded)
        if alternatives:
            retained.append(
                NodeDecision(
                    node_id=path.node_id,
                    depth=path.depth,
                    alternative_relation_ids=alternatives,
                    reason="independent alternative support remains valid",
                )
            )
        else:
            reopened.append(
                NodeDecision(
                    node_id=path.node_id,
                    depth=path.depth,
                    alternative_relation_ids=(),
                    reason="depends on the corrected source with no independent support",
                )
            )
    return StalenessReport(
        changed_ids=tuple(sorted(changed_ids, key=str)),
        reopened=tuple(reopened),
        retained=tuple(retained),
    )
