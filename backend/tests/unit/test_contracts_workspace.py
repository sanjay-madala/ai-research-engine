from __future__ import annotations

import pytest

from app.workspace.base import UnknownReference, collect_references, verify_references


def test_unknown_references_are_rejected() -> None:
    with pytest.raises(UnknownReference):
        verify_references(["claim-1", "claim-99"], ["claim-1", "claim-2"])


def test_known_references_pass() -> None:
    verify_references(["claim-1", "claim-2"], ["claim-1", "claim-2"])


def test_collect_references_from_mapping() -> None:
    assert collect_references({"claims": ["a", "b"], "objections": ["c"]}) == ["a", "b", "c"]
