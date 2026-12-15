"""Build the reproducible 25-record stratified calibration fixture (spec section 18.1, day 2).

Two independent PRNG streams: ``selection`` decides each record's stratum
(year, domain) and which synthetic failure case it carries; ``detail`` fills in
reviews, ratings, versions and reply chains. Given a seed the output is
byte-identical, so the committed fixture can be regenerated and verified.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
from pathlib import Path
from typing import Any

SEED = 20261216
DETAIL_STREAM_OFFSET = 0xA11CE
RECORD_COUNT = 25
DOMAINS = ("nlp", "cv", "rl", "theory", "systems", "robustness", "graphs", "speech")
YEARS = tuple(range(2018, 2027))
SPECIAL_CASES = (
    "withdrawn",
    "withdrawn",
    "desk_rejected",
    "accepted_comparison",
    "no_code",
    "missing_review",
    "contradictory_reviews",
    "multi_revision",
    "unreadable_table",
    "conflicting_numbers",
)
CLAIMS = (
    "matched baseline",
    "variance reporting",
    "scaling evidence",
    "ablation coverage",
    "prior-work comparison",
)
DEFAULT_OUT = (
    Path(__file__).resolve().parents[1]
    / "tests"
    / "fixtures"
    / "corpus"
    / "stratified_fixture.json"
)


def _reviews(rng: random.Random, count: int) -> list[dict[str, Any]]:
    reviews: list[dict[str, Any]] = []
    for number in range(count):
        rating = rng.randint(3, 7)
        stance = "positive" if rating >= 5 else "negative"
        claim = CLAIMS[rng.randrange(len(CLAIMS))]
        reviews.append(
            {
                "reviewer": f"R{number + 1}",
                "rating": rating,
                "stance": stance,
                "claim": claim,
                "text": f"Reviewer {number + 1} is {stance} about the {claim}.",
            }
        )
    return reviews


def _contradictory_reviews(rng: random.Random) -> list[dict[str, Any]]:
    claim = CLAIMS[rng.randrange(len(CLAIMS))]
    return [
        {
            "reviewer": "R1",
            "rating": 7,
            "stance": "positive",
            "claim": claim,
            "text": f"The {claim} is convincing.",
        },
        {
            "reviewer": "R2",
            "rating": 2,
            "stance": "negative",
            "claim": claim,
            "text": f"The {claim} is not supported.",
        },
    ]


def _record(
    index: int, case: str | None, year: int, domain: str, rng: random.Random
) -> dict[str, Any]:
    record: dict[str, Any] = {
        "record_id": f"cal-{index + 1:03d}",
        "forum_id": f"fixture-{index + 1:04d}",
        "family_id": f"fixture-{index + 1:04d}",
        "year": year,
        "domain": domain,
        "decision": "peer_reviewed_rejection",
        "label_source": "venue_verified" if rng.random() < 0.5 else "dataset_reported",
        "has_code": True,
        "versions": ["v1"],
        "reviews": _reviews(rng, rng.randint(1, 3)),
        "replies": [f"reply-{index + 1}-1"] if rng.random() < 0.5 else [],
        "table_status": "ok",
        "numbers_status": "ok",
    }
    if case == "withdrawn":
        record["decision"] = "withdrawal"
        record["reviews"] = _reviews(rng, 1)
    elif case == "desk_rejected":
        record["decision"] = "desk_rejection"
        record["reviews"] = []
    elif case == "accepted_comparison":
        record["decision"] = "acceptance"
        record["label_source"] = "venue_verified"
    elif case == "no_code":
        record["has_code"] = False
    elif case == "missing_review":
        record["reviews"] = []
    elif case == "contradictory_reviews":
        record["reviews"] = _contradictory_reviews(rng)
    elif case == "multi_revision":
        record["versions"] = ["v1", "v2", "v3"]
        record["replies"] = [f"reply-{index + 1}-1", f"reply-{index + 1}-2"]
    elif case == "unreadable_table":
        record["table_status"] = "unreadable"
    elif case == "conflicting_numbers":
        record["numbers_status"] = "conflicting"
    return record


def build_fixture(seed: int = SEED) -> dict[str, Any]:
    selection = random.Random(seed)
    detail = random.Random(seed ^ DETAIL_STREAM_OFFSET)
    years = list(YEARS)
    domains = list(DOMAINS)
    cases = list(SPECIAL_CASES)
    selection.shuffle(years)
    selection.shuffle(domains)
    selection.shuffle(cases)
    records = [
        _record(
            index,
            cases[index] if index < len(cases) else None,
            years[index % len(years)],
            domains[index % len(domains)],
            detail,
        )
        for index in range(RECORD_COUNT)
    ]
    records.sort(key=lambda record: record["record_id"])
    return {
        "schema_version": "1.0",
        "seed": seed,
        "streams": {"selection": seed, "detail": seed ^ DETAIL_STREAM_OFFSET},
        "record_count": len(records),
        "records": records,
    }


def write_fixture(path: Path, seed: int = SEED) -> str:
    text = json.dumps(build_fixture(seed), indent=2, sort_keys=True) + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return hashlib.sha256(text.encode()).hexdigest()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--seed", type=int, default=SEED)
    args = parser.parse_args()
    digest = write_fixture(args.out, args.seed)
    print(f"wrote {args.out} sha256={digest}")


if __name__ == "__main__":
    main()
