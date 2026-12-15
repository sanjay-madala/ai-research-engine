from __future__ import annotations

from app.extract.numerics import NumericKind, second_numerical_pass
from app.extract.parser import FixtureTextParser

NUMERIC_MD = """# Results

Accuracy improves by 3 pp on ImageNet. Latency drops by 12% relative to the baseline. Accuracy goes from 60% to 63% on CIFAR. Accuracy reaches 81.5 on ImageNet. Accuracy improves to 82.3 on CIFAR.

| Metric | Value |
|---|---|
| Accuracy | 81.5 |
| Latency | 12.0 |

$$
L = \\frac{1}{2} ??
$$
"""


def _report(md: str = NUMERIC_MD):
    return second_numerical_pass(FixtureTextParser().parse("v1", md))


def test_percentage_points_and_relative_percentages_are_distinguished() -> None:
    findings = _report().findings
    pp = [f for f in findings if f.kind == NumericKind.PERCENTAGE_POINTS]
    relative = [f for f in findings if f.kind == NumericKind.RELATIVE_PERCENTAGE]
    assert any(f.value == 3.0 and "pp" in f.text for f in pp)
    assert any(f.value == 3.0 and "from 60% to 63%" in f.text for f in pp)
    assert any(f.value == 12.0 for f in relative)


def test_percentage_levels_are_not_mistaken_for_changes() -> None:
    report = _report("Accuracy is 81.5% on ImageNet.")
    finding = report.findings[0]
    assert finding.kind == NumericKind.ABSOLUTE
    assert finding.value == 81.5


def test_conflicting_number_between_text_and_table_is_flagged() -> None:
    conflicts = [f for f in _report().findings if f.status == "conflict"]
    assert len(conflicts) == 1
    assert "82.3" in conflicts[0].reason
    assert "81.5" in conflicts[0].reason


def test_text_number_matching_the_table_is_verified() -> None:
    verified = [
        f
        for f in _report().findings
        if f.status == "verified" and f.kind == NumericKind.ABSOLUTE and f.value == 81.5
    ]
    assert len(verified) == 1


def test_ambiguous_columns_are_flagged_with_a_reason() -> None:
    ambiguous = [f for f in _report().findings if f.status == "ambiguous"]
    assert ambiguous
    assert any("Value" in f.reason for f in ambiguous)
    duplicate = _report("| Acc | Acc |\n|---|---|\n| 1 | 2 |")
    assert any("duplicate" in f.reason for f in duplicate.findings)


def test_unreadable_math_is_flagged_with_a_reason() -> None:
    unreadable = [f for f in _report().findings if f.status == "unreadable"]
    assert len(unreadable) == 1
    assert "??" in unreadable[0].reason


def test_missing_values_are_never_treated_as_zero() -> None:
    report = _report("Latency drops on the held-out set.")
    assert report.findings == ()
    table_only = _report("| Metric | Value |\n|---|---|\n| Accuracy | - |")
    assert all(f.value is None or f.value != 0 for f in table_only.findings)


def test_every_finding_carries_a_locator() -> None:
    assert all(f.locator.startswith("section-") for f in _report().findings)


def test_table_without_numeric_values_is_unreadable_not_conflict() -> None:
    report = _report("Accuracy improves to 77.0.\n\n| Metric | Value |\n|---|---|\n| Accuracy | N/A |")
    assert "conflict" not in {finding.status for finding in report.findings}
    unreadable = [finding for finding in report.findings if finding.status == "unreadable"]
    assert unreadable
    assert unreadable[0].reason


def test_percentage_range_without_from_keeps_both_bounds_as_levels() -> None:
    findings = _report("Accuracy improved 60% to 63% on CIFAR.").findings
    assert {(finding.value, finding.kind) for finding in findings} == {
        (60.0, NumericKind.ABSOLUTE),
        (63.0, NumericKind.ABSOLUTE),
    }
