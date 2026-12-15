"""Reversible paper-family merges with split history (spec section 6.2).

A merge records each member's previous family so a later split restores the
old membership exactly, and both events stay in the family's history.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal


@dataclass(frozen=True)
class FamilyEvent:
    action: Literal["merge", "split"]
    family_id: uuid.UUID
    members: tuple[uuid.UUID, ...]
    previous: tuple[tuple[uuid.UUID, uuid.UUID | None], ...]
    actor: str
    reason: str
    timestamp: datetime


@dataclass
class FamilyRegistry:
    _family: dict[uuid.UUID, uuid.UUID] = field(default_factory=dict)
    _history: list[FamilyEvent] = field(default_factory=list)
    _consumed_merges: set[int] = field(default_factory=set)

    def family_of(self, work_id: uuid.UUID) -> uuid.UUID | None:
        return self._family.get(work_id)

    def merge(
        self,
        family_id: uuid.UUID,
        left: uuid.UUID,
        right: uuid.UUID,
        *,
        actor: str,
        reason: str,
        timestamp: datetime,
    ) -> FamilyEvent:
        members = (left, right) if left != right else (left,)
        previous = tuple((member, self._family.get(member)) for member in members)
        for member in members:
            self._family[member] = family_id
        event = FamilyEvent(
            action="merge",
            family_id=family_id,
            members=members,
            previous=previous,
            actor=actor,
            reason=reason,
            timestamp=timestamp,
        )
        self._history.append(event)
        return event

    def split(
        self,
        family_id: uuid.UUID,
        member: uuid.UUID,
        *,
        actor: str,
        reason: str,
        timestamp: datetime,
    ) -> FamilyEvent:
        prior: uuid.UUID | None = None
        for index in range(len(self._history) - 1, -1, -1):
            event = self._history[index]
            if index in self._consumed_merges:
                continue
            if event.action != "merge" or event.family_id != family_id:
                continue
            for candidate, previous_family in event.previous:
                if candidate == member:
                    prior = previous_family
                    self._consumed_merges.add(index)
                    break
            else:
                continue
            break
        if prior is None:
            self._family.pop(member, None)
        else:
            self._family[member] = prior
        event = FamilyEvent(
            action="split",
            family_id=family_id,
            members=(member,),
            previous=((member, prior),),
            actor=actor,
            reason=reason,
            timestamp=timestamp,
        )
        self._history.append(event)
        return event

    def history(self, family_id: uuid.UUID) -> tuple[FamilyEvent, ...]:
        return tuple(event for event in self._history if event.family_id == family_id)
