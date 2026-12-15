"""Objection taxonomy mapping (spec section 5.2).

A reviewer's assessment, the official rejection rationale and the engine's
inference are separate fields elsewhere; this module only produces the engine's
classification of an issue text into one or more ``ObjectionCode`` values.
Deterministic keyword rules run first. When they find nothing and a
``ModelCaller`` is supplied, the model may suggest codes, but every suggestion
is validated against the enum and invalid codes are recorded and discarded.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from app.domain.types import ObjectionCode
from app.extract.model import ModelCaller, ModelRequest, ModelTask

TAXONOMY_KEYWORDS: Mapping[ObjectionCode, tuple[str, ...]] = {
    ObjectionCode.BASE: (
        "baseline",
        "comparator",
        "comparison",
        "compare",
        "matched resources",
        "tuning",
    ),
    ObjectionCode.ABL: ("ablation", "component", "attribution", "which part", "sensitivity"),
    ObjectionCode.STAT: (
        "variance",
        "significance",
        "confidence",
        "confound",
        "leakage",
        "error bar",
        "seed",
        "statistical",
        "sample size",
    ),
    ObjectionCode.SCALE: ("scale", "compute", "larger model", "small model", "parameters"),
    ObjectionCode.GEN: (
        "generaliz",
        "external validity",
        "domain",
        "only one dataset",
        "single dataset",
        "architecture",
    ),
    ObjectionCode.THEORY: ("proof", "theorem", "assumption", "derivation", "bound", "formal"),
    ObjectionCode.COST: ("cost", "latency", "expensive", "runtime", "compute budget", "efficiency"),
    ObjectionCode.NOV: (
        "novelty",
        "prior work",
        "incremental",
        "not new",
        "similar to",
        "limited contribution",
    ),
    ObjectionCode.COMM: (
        "unclear",
        "clarity",
        "presentation",
        "confusing",
        "typo",
        "ambiguous",
        "poorly written",
        "definition",
    ),
    ObjectionCode.DATA: ("dataset", "benchmark", "label noise", "data quality", "contamination"),
    ObjectionCode.INTEGRITY: (
        "integrity",
        "fabricat",
        "plagiar",
        "cannot reproduce",
        "suspicious",
        "ethical",
        "misconduct",
    ),
}

_CODE_ORDER = tuple(TAXONOMY_KEYWORDS)


@dataclass(frozen=True)
class TaxonomyAssessment:
    codes: tuple[ObjectionCode, ...]
    method: str
    rejected_codes: tuple[str, ...] = ()


def rule_codes(text: str) -> tuple[ObjectionCode, ...]:
    folded = text.casefold()
    return tuple(
        code
        for code in _CODE_ORDER
        if any(keyword in folded for keyword in TAXONOMY_KEYWORDS[code])
    )


async def map_objection(text: str, model: ModelCaller | None = None) -> TaxonomyAssessment:
    codes = rule_codes(text)
    if codes:
        return TaxonomyAssessment(codes=codes, method="rules")
    if model is None:
        return TaxonomyAssessment(codes=(ObjectionCode.OTHER,), method="rules")
    response = await model.complete(
        ModelRequest(task=ModelTask.TAXONOMY, payload={"text": text})
    )
    raw_codes = response.output.get("codes", [])
    valid: list[ObjectionCode] = []
    rejected: list[str] = []
    for raw in raw_codes if isinstance(raw_codes, list) else []:
        try:
            code = ObjectionCode(str(raw))
        except ValueError:
            rejected.append(str(raw))
            continue
        if code not in valid:
            valid.append(code)
    if not valid:
        return TaxonomyAssessment(
            codes=(ObjectionCode.OTHER,), method="model", rejected_codes=tuple(rejected)
        )
    return TaxonomyAssessment(codes=tuple(valid), method="model", rejected_codes=tuple(rejected))
