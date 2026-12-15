"""Shared conformance tests for every ArtifactStore implementation."""

from __future__ import annotations

import asyncio
import hashlib
from collections.abc import Awaitable, Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

import boto3
import pytest
from moto import mock_aws

from app.store.artifacts import (
    ArtifactVerificationError,
    LocalFileArtifactStore,
    S3ArtifactStore,
)
from app.store.base import ArtifactRef, ArtifactStore

BUCKET = "secondlook-artifacts"


@dataclass
class ArtifactBackend:
    store: ArtifactStore
    corrupt: Callable[[str], Awaitable[None]]


@pytest.fixture(params=["local", "s3"])
def artifact_backend(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[ArtifactBackend]:
    if request.param == "local":
        root = tmp_path / "artifacts"
        store = LocalFileArtifactStore(root)

        async def corrupt(digest: str) -> None:
            target = next(path for path in root.rglob("*") if path.is_file() and path.name == digest)
            target.write_bytes(b"corrupted")

        yield ArtifactBackend(store=store, corrupt=corrupt)
    else:
        with mock_aws():
            client = boto3.client("s3", region_name="us-east-1")
            client.create_bucket(Bucket=BUCKET)
            store = S3ArtifactStore(bucket=BUCKET, client=client)

            async def corrupt(digest: str) -> None:
                await asyncio.to_thread(
                    client.put_object,
                    Bucket=BUCKET,
                    Key=f"artifacts/{digest}",
                    Body=b"corrupted",
                )

            yield ArtifactBackend(store=store, corrupt=corrupt)


async def test_put_is_content_addressed_and_readable(artifact_backend: ArtifactBackend) -> None:
    store = artifact_backend.store
    data = b"evidence bytes"
    ref = await store.put(data, "application/pdf")

    assert ref.digest == hashlib.sha256(data).hexdigest()
    assert ref.size == len(data)
    assert ref.content_type == "application/pdf"
    assert await store.exists(ref.digest)
    assert await store.get(ref) == data

    again = await store.put(data, "application/pdf")
    assert again.digest == ref.digest


async def test_distinct_content_gets_distinct_digest(artifact_backend: ArtifactBackend) -> None:
    store = artifact_backend.store
    first = await store.put(b"one", "text/plain")
    second = await store.put(b"two", "text/plain")
    assert first.digest != second.digest
    assert not await store.exists("0" * 64)
    assert await store.get(first) == b"one"
    assert await store.get(second) == b"two"


async def test_corrupted_blob_is_rejected(artifact_backend: ArtifactBackend) -> None:
    ref = await artifact_backend.store.put(b"good bytes", "text/plain")
    await artifact_backend.corrupt(ref.digest)
    with pytest.raises(ArtifactVerificationError):
        await artifact_backend.store.get(ref)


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
    missing = ArtifactRef(digest="f" * 64, size=0, content_type="text/plain")
    with pytest.raises(FileNotFoundError):
        await store.get(missing)
