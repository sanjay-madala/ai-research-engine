from __future__ import annotations

import pytest

from app.workspace.base import EvidenceItem, PackedRequest, PackingLimits, TokenCounter
from app.workspace.packing import ContextPacker, PackingError, merge_manifests
from app.workspace.tokens import CharRatioCounter

COUNTER = CharRatioCounter(chars_per_token=1.0)
MODEL = "fixture-model"
PROMPT_VERSION = "prompt-v1"
HUGE = 1_000_000


class RecordingCounter:
    def __init__(self) -> None:
        self.counted: list[str] = []

    def count(self, text: str) -> int:
        self.counted.append(text)
        return len(text)


def _item(
    item_id: str,
    text: str | None = None,
    *,
    mandatory: bool = False,
    group_id: str | None = None,
    mechanism: str | None = None,
    relevance: float = 0.0,
    kind: str = "claim",
) -> EvidenceItem:
    return EvidenceItem(
        id=item_id,
        kind=kind,
        text=text if text is not None else item_id,
        mandatory=mandatory,
        group_id=group_id,
        mechanism=mechanism,
        relevance=relevance,
    )


def _limits(max_input_tokens: int, *, max_cost_usd: float = HUGE) -> PackingLimits:
    return PackingLimits(
        max_input_tokens=max_input_tokens,
        max_output_tokens=100,
        max_cost_usd=max_cost_usd,
    )


def _pack(
    packer: ContextPacker, items: list[EvidenceItem], max_input_tokens: int = HUGE
) -> tuple[PackedRequest, ...]:
    return packer.pack(items, _limits(max_input_tokens), COUNTER, MODEL, PROMPT_VERSION)


def _request_tokens(packer: ContextPacker, items: list[EvidenceItem]) -> int:
    (request,) = _pack(packer, items)
    return request.manifest.token_count


def test_manifest_accounts_for_every_input_id_exactly_once() -> None:
    packer = ContextPacker()
    items = [_item("a"), _item("b"), _item("c")]

    (request,) = _pack(packer, items)
    manifest = request.manifest

    assert set(manifest.included_ids) | set(manifest.omitted_ids) == {"a", "b", "c"}
    assert not set(manifest.included_ids) & set(manifest.omitted_ids)
    assert manifest.order == manifest.included_ids
    assert manifest.token_count == COUNTER.count(request.text)
    assert manifest.model == MODEL
    assert manifest.prompt_version == PROMPT_VERSION
    assert manifest.partitioned is False


def test_empty_input_still_produces_a_counted_request() -> None:
    (request,) = _pack(ContextPacker(), [])

    assert request.manifest.included_ids == ()
    assert request.manifest.omitted_ids == ()
    assert request.manifest.token_count == COUNTER.count(request.text)


def test_token_count_is_taken_from_the_final_serialized_request() -> None:
    counter = RecordingCounter()
    packer = ContextPacker()
    items = [_item("claim-1"), _item("crit-1")]

    (request,) = packer.pack(items, _limits(HUGE), counter, MODEL, PROMPT_VERSION)

    assert counter.counted[-1] == request.text
    assert "claim-1" in request.text
    assert "crit-1" in request.text


def test_ids_and_delimiters_contribute_to_the_count() -> None:
    packer = ContextPacker()

    short = _request_tokens(packer, [_item("a", "same text")])
    long = _request_tokens(packer, [_item("a-much-longer-id", "same text")])

    assert long - short == len("a-much-longer-id") - len("a")


def test_tool_schemas_are_part_of_the_counted_request() -> None:
    schemas = [{"name": "lookup", "parameters": {"type": "object"}}]
    plain = ContextPacker()
    with_tools = ContextPacker(tool_schemas=schemas)

    assert _request_tokens(with_tools, []) > _request_tokens(plain, [])
    (request,) = _pack(with_tools, [])
    assert '"name":"lookup"' in request.text


def test_claim_is_kept_adjacent_to_its_objection() -> None:
    packer = ContextPacker()
    claim = _item("claim-1", "c" * 20, group_id="g1")
    objection = _item("crit-1", "o" * 20, group_id="g1", kind="objection")
    other = _item("other", "x" * 200)
    exact_limit = _request_tokens(packer, [claim, objection])

    (request,) = _pack(packer, [claim, objection, other], exact_limit)

    included = set(request.manifest.included_ids)
    assert ("claim-1" in included) == ("crit-1" in included)
    assert {"claim-1", "crit-1"} <= included
    assert "other" in request.manifest.omitted_ids


def test_whole_group_is_omitted_instead_of_truncated() -> None:
    packer = ContextPacker()
    first = _item("claim-1", "c" * 20, group_id="g1")
    second = _item("crit-1", "o" * 20, group_id="g1", kind="objection")
    one_item_limit = _request_tokens(packer, [first])

    (request,) = _pack(packer, [first, second], one_item_limit)

    assert request.manifest.included_ids == ()
    assert set(request.manifest.omitted_ids) == {"claim-1", "crit-1"}


def test_mandatory_items_are_packed_before_relevant_optional_ones() -> None:
    packer = ContextPacker()
    mandatory = _item("must", "m" * 20, mandatory=True)
    attractive = _item("nice", "n" * 20, relevance=99.0)
    mandatory_only_limit = _request_tokens(packer, [mandatory])

    (request,) = _pack(packer, [attractive, mandatory], mandatory_only_limit)

    assert "must" in request.manifest.included_ids
    assert "nice" in request.manifest.omitted_ids


def test_fill_spreads_across_underrepresented_mechanisms_over_raw_relevance() -> None:
    packer = ContextPacker()
    a1 = _item("a1", "x" * 10, mechanism="A", relevance=0.9)
    a2 = _item("a2", "x" * 10, mechanism="A", relevance=0.8)
    b1 = _item("b1", "x" * 10, mechanism="B", relevance=0.1)

    (request,) = _pack(packer, [a1, a2, b1])

    assert request.manifest.order == ("a1", "b1", "a2")


def test_bridge_group_credits_all_of_its_mechanisms_in_balancing() -> None:
    packer = ContextPacker()
    a1 = _item("a1", "x" * 10, mechanism="A", relevance=0.9)
    b1 = _item("b1", "x" * 10, mechanism="B", relevance=0.8)
    bridge_claim = _item("bridge-claim", "x" * 10, group_id="bridge", mechanism="A", relevance=0.5)
    bridge_peer = _item(
        "bridge-crit", "x" * 10, group_id="bridge", mechanism="B", relevance=0.5
    )
    c1 = _item("c1", "x" * 10, mechanism="C", relevance=0.1)

    (request,) = _pack(packer, [a1, b1, bridge_claim, bridge_peer, c1])

    assert request.manifest.order == ("a1", "b1", "c1", "bridge-claim", "bridge-crit")


def test_over_limit_partitions_by_mechanism_and_marks_every_request() -> None:
    packer = ContextPacker()
    items = [
        _item("a1", "x" * 10, mechanism="A"),
        _item("a2", "x" * 10, mechanism="A"),
        _item("a3", "x" * 10, mechanism="A"),
        _item("b1", "x" * 10, mechanism="B"),
        _item("b2", "x" * 10, mechanism="B"),
        _item("b3", "x" * 10, mechanism="B"),
    ]
    one_item_limit = _request_tokens(packer, [items[0]])

    requests = _pack(packer, items, one_item_limit)

    assert len(requests) == 2
    assert all(request.manifest.partitioned for request in requests)
    assert all(request.manifest.token_count <= one_item_limit for request in requests)
    merged = merge_manifests(requests)
    assert len(merged.included_ids) == 2
    assert len(merged.omitted_ids) == 4


def test_bridge_group_overlaps_every_partition_and_merges_by_stable_id() -> None:
    packer = ContextPacker()
    bridge_claim = _item("bridge-claim", "c" * 20, group_id="bridge", mechanism="A")
    bridge_objection = _item(
        "bridge-crit", "o" * 20, group_id="bridge", mechanism="B", kind="objection"
    )
    a_only = _item("a-only", "a" * 10, mechanism="A")
    b_only = _item("b-only", "b" * 10, mechanism="B")
    bridge_limit = _request_tokens(packer, [bridge_claim, bridge_objection, a_only])

    requests = _pack(packer, [bridge_claim, bridge_objection, a_only, b_only], bridge_limit)

    assert len(requests) == 2
    for request in requests:
        assert {"bridge-claim", "bridge-crit"} <= set(request.manifest.included_ids)
    merged = merge_manifests(requests)
    assert merged.included_ids.count("bridge-claim") == 1
    assert merged.partitioned is True
    assert merged.token_count == sum(r.manifest.token_count for r in requests)


def test_merged_token_count_counts_bridge_groups_once() -> None:
    packer = ContextPacker()
    bridge_claim = _item("bridge-claim", "c" * 20, group_id="bridge", mechanism="A")
    bridge_objection = _item(
        "bridge-crit", "o" * 20, group_id="bridge", mechanism="B", kind="objection"
    )
    a_only = _item("a-only", "a" * 10, mechanism="A")
    b_only = _item("b-only", "b" * 10, mechanism="B")
    items = [bridge_claim, bridge_objection, a_only, b_only]
    bridge_limit = _request_tokens(packer, [bridge_claim, bridge_objection, a_only])

    requests = _pack(packer, items, bridge_limit)
    merged = merge_manifests(requests, items, COUNTER)

    assert merged.token_count == _request_tokens(packer, items)
    assert merged.token_count < sum(request.manifest.token_count for request in requests)


def test_empty_partition_requests_are_not_emitted() -> None:
    packer = ContextPacker()
    a = _item("a1", "x" * 100, mechanism="A")
    b = _item("b1", "y" * 100, mechanism="B")
    tiny_limit = _request_tokens(packer, []) + 10

    requests = _pack(packer, [a, b], tiny_limit)

    assert len(requests) == 1
    assert requests[0].manifest.included_ids == ()
    merged = merge_manifests(requests)
    assert set(merged.omitted_ids) == {"a1", "b1"}


def test_a_partition_with_no_local_evidence_folds_into_a_kept_one() -> None:
    packer = ContextPacker()
    a = _item("a1", "x" * 10, mechanism="A")
    b = _item("b1", "y" * 200, mechanism="B")
    one_item_limit = _request_tokens(packer, [a])

    requests = _pack(packer, [a, b], one_item_limit)

    assert len(requests) == 1
    assert requests[0].manifest.included_ids == ("a1",)
    assert "b1" in merge_manifests(requests).omitted_ids


def test_a_single_mandatory_item_over_the_limit_raises_a_clear_error() -> None:
    packer = ContextPacker()
    oversized = _item("oversized-mandatory", "x" * 500, mandatory=True)

    with pytest.raises(PackingError, match="oversized-mandatory"):
        _pack(packer, [oversized], max_input_tokens=50)


def test_cost_cap_rejects_a_request_that_cannot_be_afforded() -> None:
    packer = ContextPacker(price=lambda input_tokens, output_tokens: 1.0)
    limits = _limits(HUGE, max_cost_usd=0.5)

    with pytest.raises(PackingError, match="cost"):
        packer.pack([_item("must", mandatory=True)], limits, COUNTER, MODEL, PROMPT_VERSION)


def test_cost_cap_drops_optional_items_that_would_exceed_it() -> None:
    price_per_token = 0.0001
    packer = ContextPacker(price=lambda input_tokens, output_tokens: input_tokens * price_per_token)
    items = [_item("one", "x" * 50), _item("two", "y" * 50)]
    one_item_cost = price_per_token * _request_tokens(packer, [items[0]])
    limits = _limits(HUGE, max_cost_usd=one_item_cost)

    (request,) = packer.pack(items, limits, COUNTER, MODEL, PROMPT_VERSION)

    assert len(request.manifest.included_ids) == 1
    assert packer.price(request.manifest.token_count, limits.max_output_tokens) <= (
        limits.max_cost_usd
    )


def test_non_positive_input_limit_is_rejected() -> None:
    with pytest.raises(PackingError):
        _pack(ContextPacker(), [_item("a")], max_input_tokens=0)


def test_duplicate_ids_are_rejected() -> None:
    with pytest.raises(PackingError, match="duplicate"):
        _pack(ContextPacker(), [_item("a"), _item("a", "other text")])


def test_counter_protocol_is_what_the_packer_uses() -> None:
    class FixedCounter:
        def count(self, text: str) -> int:
            return 7

    packer = ContextPacker()

    counter: TokenCounter = FixedCounter()
    (request,) = packer.pack([_item("a")], _limits(HUGE), counter, MODEL, PROMPT_VERSION)

    assert request.manifest.token_count == 7
