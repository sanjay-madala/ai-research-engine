"""Shared conformance tests for every ArtifactStore implementation."""

from __future__ import annotations

import hashlib
from collections.abc import Iterator
from pathlib import Path

import boto3
import pytest
from moto import mock_aws

from app.store.artifacts import LocalFileArtifactStore, S3ArtifactStore
from app.store.base import ArtifactStore


@pytest.fixture(params=["local", "s3"])
def artifact_store(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[ArtifactStore]:
    if request.param == "local":
        yield LocalFileArtifactStore(tmp_path / "artifacts")
    else:
        with mock_aws():
            client = boto3.client("s3", region_name="us-east-1")
            client.create_bucket(Bucket="secondlook-artifacts")
            yield S3ArtifactStore(bucket="secondlook-artifacts", client=client)


async def test_put_is_content_addressed_and_readable(artifact_store: ArtifactStore) -> None:
    data = b"evidence bytes"
    ref = await artifact_store.put(data, "application/pdf")

    assert ref.digest == hashlib.sha256(data).hexdigest()
    assert ref.size == len(data)
    assert ref.content_type == "application/pdf"
    assert await artifact_store.exists(ref.digest)
    assert await artifact_store.get(ref) == data

    again = await artifact_store.put(data, "application/pdf")
    assert again.digest == ref.digest


async def test_distinct_content_gets_distinct_digest(artifact_store: ArtifactStore) -> None:
    first = await artifact_store.put(b"one", "text/plain")
    second = await artifact_store.put(b"two", "text/plain")
    assert first.digest != second.digest
    assert not await artifact_store.exists("0" * 64)
    assert await artifact_store.get(first) == b"one"
    assert await artifact_store.get(second) == b"two"


async def test_local_store_writes_atomically_without_temp_leftovers(tmp_path: Path) -> None:
    root = tmp_path / "artifacts"
    store = LocalFileArtifactStore(root)
    ref = await store.put(b"payload", "text/plain")

    files = [path for path in root.rglob("*") if path.is_file()]
    assert len(files) == 1
    assert files[0].read_bytes() == b"payload"
    assert ref.digest in files[0].name


async def test_local_store_get_missing_digest_raises(tmp_path: Path) -> None:
    store = LocalFileArtifactStore(tmp_path / "artifacts")
    from app.store.base import ArtifactRef

    missing = ArtifactRef(digest="f" * 64, size=0, content_type="text/plain")
    with pytest.raises(FileNotFoundError):
        await store.get(missing)
