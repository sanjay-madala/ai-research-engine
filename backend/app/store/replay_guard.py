"""Snapshot manifest hashing and the replay guard (spec §2.1, AT-06).

A replay snapshot is a sealed manifest of permitted record IDs and their
hashes with a cutoff. Anything outside the manifest, anything whose hash no
longer matches, and anything whose public time is after the cutoff (or missing,
which in replay means unavailable) is rejected before it can reach a model,
index, cache or export.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from datetime import datetime

from app.domain.errors import DomainError
from app.domain.types import Mode, MutableRecord, Snapshot, Version


class ReplayViolation(DomainError):
    """A record may not be shown in the requested snapshot."""


def canonical_record_json(record: MutableRecord) -> str:
    return json.dumps(
        record.model_dump(mode="json"),
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )


def record_hash(record: MutableRecord) -> str:
    return hashlib.sha256(canonical_record_json(record).encode("utf-8")).hexdigest()


def manifest_digest(
    *,
    mode: Mode,
    cutoff: datetime | None,
    policy_version: str,
    index_version: str,
    record_hashes: Mapping[str, str],
) -> str:
    document = {
        "mode": mode.value,
        "cutoff": cutoff.isoformat() if cutoff is not None else None,
        "policy_version": policy_version,
        "index_version": index_version,
        "records": dict(sorted(record_hashes.items())),
    }
    encoded = json.dumps(document, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def record_public_time(record: MutableRecord) -> datetime | None:
    """First public availability, falling back to the record's envelope time.

    Versions must declare their public time; for derived records (spans,
    claims, ...) the envelope creation time is the conservative proxy available
    to a guard that only receives the record.
    """
    if isinstance(record, Version):
        return record.public_time
    public_time = getattr(record, "public_time", None)
    if isinstance(public_time, datetime):
        return public_time
    return record.created_at


def assert_permitted(snapshot: Snapshot, record: MutableRecord) -> None:
    if snapshot.sealed_at is None:
        raise ReplayViolation(
            "snapshot_unsealed",
            "replay requires a sealed snapshot",
            field="snapshot_id",
        )
    if record.id not in snapshot.permitted_record_ids:
        raise ReplayViolation(
            "record_not_permitted",
            f"record {record.id} is not in the sealed manifest",
            field="record_id",
        )
    expected_hash = snapshot.record_hashes.get(str(record.id))
    if expected_hash is None:
        raise ReplayViolation(
            "record_hash_missing",
            f"record {record.id} has no sealed hash; a permitted id without a hash fails closed",
            field="record_id",
        )
    if expected_hash != record_hash(record):
        raise ReplayViolation(
            "record_hash_mismatch",
            f"record {record.id} does not match its sealed hash",
            field="record_id",
        )
    if snapshot.cutoff is None:
        return
    public_time = record_public_time(record)
    if public_time is None:
        raise ReplayViolation(
            "record_time_unavailable",
            f"record {record.id} has no time; a missing time in replay means unavailable",
            field="public_time",
        )
    if public_time > snapshot.cutoff:
        raise ReplayViolation(
            "record_after_cutoff",
            f"record {record.id} is public after the snapshot cutoff",
            field="public_time",
        )
