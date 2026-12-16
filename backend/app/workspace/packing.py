"""Context packing and verification (spec sections 8 and 8.1).

The packer counts tokens on the final serialized request with the injected
``TokenCounter`` - delimiters, IDs and tool schemas included - and never emits
a request above the usable input limit or the approved cost cap.

Packing rules:

- claims stay adjacent to their objections and counterevidence: items sharing
  a ``group_id`` are packed as one whole group, never split;
- mandatory sources go first, then space is filled by relevance while
  spreading across underrepresented mechanisms;
- when everything does not fit, the work is partitioned by mechanism with
  overlapping bridge groups (groups spanning mechanisms, plus mandatory
  groups), every request is marked ``partitioned=True``, and
  :func:`merge_manifests` merges the results by stable ID.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace

from app.workspace.base import (
    EvidenceItem,
    PackedRequest,
    PackingLimits,
    PackingManifest,
    TokenCounter,
)

PriceFunction = Callable[[int, int], float]
"""Estimate one request's USD price from (input tokens, output tokens)."""

UNASSIGNED_MECHANISM = "unassigned"


class PackingError(ValueError):
    """No request can be built within the declared token or cost limits."""


def _free(input_tokens: int, output_tokens: int) -> float:
    return 0.0


@dataclass(frozen=True)
class _Group:
    items: tuple[EvidenceItem, ...]
    relevance: float
    mandatory: bool
    mechanisms: frozenset[str]
    position: int


def _group_items(items: Sequence[EvidenceItem]) -> tuple[_Group, ...]:
    buckets: dict[str, list[EvidenceItem]] = {}
    order: list[str] = []
    for item in items:
        key = item.group_id if item.group_id is not None else f"item:{item.id}"
        if key not in buckets:
            buckets[key] = []
            order.append(key)
        buckets[key].append(item)

    groups: list[_Group] = []
    for position, key in enumerate(order):
        members = tuple(buckets[key])
        groups.append(
            _Group(
                items=members,
                relevance=max(item.relevance for item in members),
                mandatory=any(item.mandatory for item in members),
                mechanisms=frozenset(
                    item.mechanism or UNASSIGNED_MECHANISM for item in members
                ),
                position=position,
            )
        )
    return tuple(groups)


def _partition_keys(items: Sequence[EvidenceItem]) -> tuple[str, ...]:
    return tuple(sorted({item.mechanism or UNASSIGNED_MECHANISM for item in items}))


def _attr(value: str) -> str:
    return value.replace("&", "&amp;").replace('"', "&quot;")


class ContextPacker:
    """Spec section 8.1 packer over whole evidence groups."""

    def __init__(
        self,
        *,
        tool_schemas: Sequence[Mapping[str, object]] = (),
        price: PriceFunction = _free,
    ) -> None:
        self.tool_schemas = tuple(tool_schemas)
        self.price = price

    def pack(
        self,
        items: Sequence[EvidenceItem],
        limits: PackingLimits,
        counter: TokenCounter,
        model: str,
        prompt_version: str,
    ) -> tuple[PackedRequest, ...]:
        self._validate(items, limits)
        groups = _group_items(items)

        single = self._pack_groups(
            groups, limits, counter, model, prompt_version, partitioned=False
        )
        if not single.manifest.omitted_ids:
            return (single,)

        return _without_redundant_requests(
            tuple(
                self._pack_groups(
                    [group for group in groups if key in group.mechanisms or group.mandatory],
                    limits,
                    counter,
                    model,
                    prompt_version,
                    partitioned=True,
                )
                for key in _partition_keys(items)
            )
        )

    def _validate(self, items: Sequence[EvidenceItem], limits: PackingLimits) -> None:
        if limits.max_input_tokens <= 0:
            raise PackingError("max_input_tokens must be positive")
        if limits.max_output_tokens < 0:
            raise PackingError("max_output_tokens must not be negative")
        if limits.max_cost_usd < 0:
            raise PackingError("max_cost_usd must not be negative")
        duplicates = sorted(
            item_id for item_id, count in Counter(item.id for item in items).items() if count > 1
        )
        if duplicates:
            raise PackingError(f"duplicate evidence ids: {', '.join(duplicates)}")

    def _pack_groups(
        self,
        groups: Sequence[_Group],
        limits: PackingLimits,
        counter: TokenCounter,
        model: str,
        prompt_version: str,
        *,
        partitioned: bool,
    ) -> PackedRequest:
        included: list[_Group] = []
        for group in (group for group in groups if group.mandatory):
            self._require_mandatory_fits(
                [*included, group], limits, counter, model, prompt_version
            )
            included.append(group)

        remaining = [group for group in groups if not group.mandatory]
        while remaining:
            represented = Counter(
                item.mechanism or UNASSIGNED_MECHANISM
                for group in included
                for item in group.items
            )
            best = min(
                remaining,
                key=lambda group: (
                    min(represented[mechanism] for mechanism in group.mechanisms),
                    -group.relevance,
                    group.position,
                ),
            )
            remaining.remove(best)
            if self._fits([*included, best], limits, counter, model, prompt_version):
                included.append(best)

        ordered = tuple(item for group in included for item in group.items)
        text = self._render(ordered, model, prompt_version)
        token_count = counter.count(text)
        if token_count > limits.max_input_tokens:
            raise PackingError(
                f"packed request needs {token_count} tokens, above the usable "
                f"input limit of {limits.max_input_tokens}"
            )
        cost = self.price(token_count, limits.max_output_tokens)
        if cost > limits.max_cost_usd:
            raise PackingError(
                f"packed request costs ${cost:.6f}, above the cost cap of "
                f"${limits.max_cost_usd:.6f}"
            )

        included_ids = tuple(item.id for item in ordered)
        included_set = set(included_ids)
        all_ids = tuple(item.id for group in groups for item in group.items)
        return PackedRequest(
            text=text,
            manifest=PackingManifest(
                included_ids=included_ids,
                omitted_ids=tuple(item_id for item_id in all_ids if item_id not in included_set),
                order=included_ids,
                token_count=token_count,
                model=model,
                prompt_version=prompt_version,
                partitioned=partitioned,
            ),
        )

    def _fits(
        self,
        groups: Sequence[_Group],
        limits: PackingLimits,
        counter: TokenCounter,
        model: str,
        prompt_version: str,
    ) -> bool:
        items = tuple(item for group in groups for item in group.items)
        token_count = counter.count(self._render(items, model, prompt_version))
        if token_count > limits.max_input_tokens:
            return False
        return self.price(token_count, limits.max_output_tokens) <= limits.max_cost_usd

    def _require_mandatory_fits(
        self,
        groups: Sequence[_Group],
        limits: PackingLimits,
        counter: TokenCounter,
        model: str,
        prompt_version: str,
    ) -> None:
        items = tuple(item for group in groups for item in group.items)
        ids = ", ".join(item.id for item in items)
        token_count = counter.count(self._render(items, model, prompt_version))
        if token_count > limits.max_input_tokens:
            raise PackingError(
                f"mandatory evidence needs {token_count} tokens, above the usable "
                f"input limit of {limits.max_input_tokens}: {ids}"
            )
        cost = self.price(token_count, limits.max_output_tokens)
        if cost > limits.max_cost_usd:
            raise PackingError(
                f"mandatory evidence costs ${cost:.6f}, above the cost cap of "
                f"${limits.max_cost_usd:.6f}: {ids}"
            )

    def _render(
        self, items: Sequence[EvidenceItem], model: str, prompt_version: str
    ) -> str:
        return render_request(items, model, prompt_version, self.tool_schemas)


def render_request(
    items: Sequence[EvidenceItem],
    model: str,
    prompt_version: str,
    tool_schemas: Sequence[Mapping[str, object]] = (),
) -> str:
    """The exact serialized request whose bytes are tokenized and counted."""
    tools = json.dumps(
        [dict(schema) for schema in tool_schemas],
        sort_keys=True,
        separators=(",", ":"),
    )
    lines = [
        f'<request model="{_attr(model)}" prompt_version="{_attr(prompt_version)}">',
        f"<tools>{tools}</tools>",
    ]
    for item in items:
        attrs = [f'id="{_attr(item.id)}"', f'kind="{_attr(item.kind)}"']
        if item.group_id is not None:
            attrs.append(f'group="{_attr(item.group_id)}"')
        if item.mechanism is not None:
            attrs.append(f'mechanism="{_attr(item.mechanism)}"')
        lines.append(f"<evidence {' '.join(attrs)}>")
        lines.append(item.text)
        lines.append("</evidence>")
    lines.append("</request>")
    return "\n".join(lines)


def _fold(target: PackedRequest, dropped: PackedRequest) -> PackedRequest:
    """Keep the target request and carry the dropped manifest's IDs into it."""
    omitted = list(target.manifest.omitted_ids)
    seen = set(omitted)
    for item_id in dropped.manifest.omitted_ids:
        if item_id not in seen:
            seen.add(item_id)
            omitted.append(item_id)
    return replace(target, manifest=replace(target.manifest, omitted_ids=tuple(omitted)))


def _without_redundant_requests(
    requests: Sequence[PackedRequest],
) -> tuple[PackedRequest, ...]:
    """Drop requests that add no context, folding their manifests into a kept one.

    A request whose included IDs are already covered by another request is pure
    duplicated overhead. Empty partitions are folded too; when every partition
    is empty, one folded request is kept so the omitted IDs stay accounted for.
    """
    non_empty = [request for request in requests if request.manifest.included_ids]
    empty = [request for request in requests if not request.manifest.included_ids]

    kept: list[PackedRequest] = []
    for request in sorted(non_empty, key=lambda entry: len(entry.manifest.included_ids)):
        included = set(request.manifest.included_ids)
        for index, existing in enumerate(kept):
            if included <= set(existing.manifest.included_ids):
                kept[index] = _fold(existing, request)
                break
        else:
            kept.append(request)

    if not kept:
        folded = requests[0]
        for request in requests[1:]:
            folded = _fold(folded, request)
        return (folded,)

    for request in empty:
        kept[0] = _fold(kept[0], request)
    return tuple(kept)


def merge_manifests(
    requests: Sequence[PackedRequest],
    items: Sequence[EvidenceItem] = (),
    counter: TokenCounter | None = None,
) -> PackingManifest:
    """Merge partitioned manifests by stable ID for the caller.

    An ID included by any partition is included once; an ID is omitted only if
    every partition that considered it omitted it.

    With a ``counter`` (and the packed ``items``) ``token_count`` is the
    unique-context size: the merged included items are rendered once and
    counted, so bridge groups repeated across partitions are not double
    counted. Without one it is the total tokens actually sent across the
    requests.
    """
    if not requests:
        raise PackingError("no packed requests to merge")

    included: list[str] = []
    seen: set[str] = set()
    omitted: list[str] = []
    omitted_seen: set[str] = set()
    for request in requests:
        for item_id in request.manifest.included_ids:
            if item_id not in seen:
                seen.add(item_id)
                included.append(item_id)
        for item_id in request.manifest.omitted_ids:
            if item_id not in omitted_seen:
                omitted_seen.add(item_id)
                omitted.append(item_id)

    first = requests[0].manifest
    if counter is None:
        token_count = sum(request.manifest.token_count for request in requests)
    else:
        by_id = {item.id: item for item in items}
        missing = sorted(item_id for item_id in included if item_id not in by_id)
        if missing:
            raise PackingError(
                f"cannot count merged context without items for: {', '.join(missing)}"
            )
        token_count = counter.count(
            render_request(
                [by_id[item_id] for item_id in included],
                first.model,
                first.prompt_version,
            )
        )
    return PackingManifest(
        included_ids=tuple(included),
        omitted_ids=tuple(item_id for item_id in omitted if item_id not in seen),
        order=tuple(included),
        token_count=token_count,
        model=first.model,
        prompt_version=first.prompt_version,
        partitioned=any(request.manifest.partitioned for request in requests),
    )
