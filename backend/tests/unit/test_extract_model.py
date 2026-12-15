from __future__ import annotations

import pytest

from app.extract.model import (
    DeterministicFixtureModel,
    FixtureResponse,
    MissingFixtureResponse,
    ModelRequest,
    ModelTask,
)


async def test_same_request_returns_the_same_fixture_output() -> None:
    payload = {"text": "unclear baseline"}
    model = DeterministicFixtureModel(
        [FixtureResponse(task=ModelTask.TAXONOMY, payload=payload, output={"codes": ["BASE"]})]
    )
    request = ModelRequest(task=ModelTask.TAXONOMY, payload=payload)
    first = await model.complete(request)
    second = await model.complete(request)
    assert first.output == second.output == {"codes": ["BASE"]}
    assert len(model.calls) == 2


async def test_unknown_request_never_fabricates_an_answer() -> None:
    model = DeterministicFixtureModel()
    with pytest.raises(MissingFixtureResponse):
        await model.complete(ModelRequest(task=ModelTask.REVIEWER, payload={"text": "x"}))


def test_request_digest_ignores_mapping_order() -> None:
    a = ModelRequest(task=ModelTask.TAXONOMY, payload={"text": "x", "n": 1})
    b = ModelRequest(task=ModelTask.TAXONOMY, payload={"n": 1, "text": "x"})
    assert a.digest() == b.digest()


async def test_different_payloads_get_their_own_fixture_output() -> None:
    model = DeterministicFixtureModel(
        [
            FixtureResponse(task=ModelTask.TAXONOMY, payload={"text": "a"}, output={"codes": ["STAT"]}),
            FixtureResponse(task=ModelTask.TAXONOMY, payload={"text": "b"}, output={"codes": ["COMM"]}),
        ]
    )
    a = await model.complete(ModelRequest(task=ModelTask.TAXONOMY, payload={"text": "a"}))
    b = await model.complete(ModelRequest(task=ModelTask.TAXONOMY, payload={"text": "b"}))
    assert a.output != b.output


async def test_callers_cannot_mutate_the_registered_fixture() -> None:
    model = DeterministicFixtureModel(
        [FixtureResponse(task=ModelTask.TAXONOMY, payload={"text": "a"}, output={"codes": ["STAT"]})]
    )
    response = await model.complete(ModelRequest(task=ModelTask.TAXONOMY, payload={"text": "a"}))
    response.output["codes"].append("OTHER")
    again = await model.complete(ModelRequest(task=ModelTask.TAXONOMY, payload={"text": "a"}))
    assert again.output == {"codes": ["STAT"]}
