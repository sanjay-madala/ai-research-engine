from __future__ import annotations

from app.domain.types import ObjectionCode
from app.extract.model import (
    DeterministicFixtureModel,
    FixtureResponse,
    ModelRequest,
    ModelTask,
)
from app.extract.taxonomy import map_objection


async def test_taxonomy_maps_keywords_to_the_spec_codes() -> None:
    assessment = await map_objection("The baseline comparison is unfair and tuning differs.")
    assert assessment.codes == (ObjectionCode.BASE,)
    assert assessment.method == "rules"


async def test_one_issue_text_can_carry_multiple_codes() -> None:
    assessment = await map_objection(
        "The baseline is missing and there are no error bars over seeds."
    )
    assert assessment.codes == (ObjectionCode.BASE, ObjectionCode.STAT)


async def test_unclassified_text_falls_back_to_other() -> None:
    assessment = await map_objection("I did not enjoy reading this.")
    assert assessment.codes == (ObjectionCode.OTHER,)


async def test_model_fallback_is_used_only_when_rules_find_nothing() -> None:
    payload = {"text": "The contribution is thin."}
    model = DeterministicFixtureModel(
        [FixtureResponse(task=ModelTask.TAXONOMY, payload=payload, output={"codes": ["NOV"]})]
    )
    assessment = await map_objection(payload["text"], model=model)
    assert assessment.codes == (ObjectionCode.NOV,)
    assert assessment.method == "model"
    assert len(model.calls) == 1

    rule_hit = await map_objection("The proof of Theorem 1 is wrong.", model=model)
    assert rule_hit.codes == (ObjectionCode.THEORY,)
    assert len(model.calls) == 1


async def test_invalid_model_codes_are_rejected_not_trusted() -> None:
    payload = {"text": "Contribution is thin."}
    model = DeterministicFixtureModel(
        [
            FixtureResponse(
                task=ModelTask.TAXONOMY,
                payload=payload,
                output={"codes": ["NOT_A_CODE", "COMM"]},
            )
        ]
    )
    assessment = await map_objection(payload["text"], model=model)
    assert assessment.codes == (ObjectionCode.COMM,)
    assert assessment.rejected_codes == ("NOT_A_CODE",)


async def test_model_output_with_no_valid_code_stays_other() -> None:
    payload = {"text": "Thin contribution."}
    model = DeterministicFixtureModel(
        [FixtureResponse(task=ModelTask.TAXONOMY, payload=payload, output={"codes": ["XYZ"]})]
    )
    assessment = await map_objection(payload["text"], model=model)
    assert assessment.codes == (ObjectionCode.OTHER,)
    assert assessment.rejected_codes == ("XYZ",)


async def test_model_request_carries_the_taxonomy_task_and_issue_text() -> None:
    payload = {"text": "Contribution is thin."}
    model = DeterministicFixtureModel(
        [FixtureResponse(task=ModelTask.TAXONOMY, payload=payload, output={"codes": ["NOV"]})]
    )
    await map_objection(payload["text"], model=model)
    assert model.calls == [ModelRequest(task=ModelTask.TAXONOMY, payload=payload)]
