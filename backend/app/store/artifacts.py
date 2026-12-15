"""Content-addressed artefact stores (ruling R3).

Both adapters implement the frozen ``ArtifactStore`` protocol: blobs are keyed
by their sha256 digest, so a write is idempotent and a read is verified by
address. The local adapter writes through a temporary file and ``os.replace``
so a crash never exposes a partial blob; the S3 adapter stores the digest as
object metadata and returns the S3 version id when versioning is enabled.
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import tempfile
from pathlib import Path
from typing import Any

import boto3  # type: ignore[import-untyped]
from botocore.exceptions import ClientError  # type: ignore[import-untyped]

from app.store.base import ArtifactRef

_MISSING_CODES = frozenset({"404", "NoSuchKey", "NotFound"})


class ArtifactVerificationError(Exception):
    """Stored bytes do not match their content address."""


def _verify(digest: str, data: bytes) -> bytes:
    actual = hashlib.sha256(data).hexdigest()
    if actual != digest:
        raise ArtifactVerificationError(
            f"artifact {digest} failed digest verification (found {actual})"
        )
    return data


def _is_missing(exc: ClientError) -> bool:
    error = exc.response.get("Error", {})
    return str(error.get("Code", "")) in _MISSING_CODES


class LocalFileArtifactStore:
    """Filesystem store rooted at ``root``; blobs live at ``<aa>/<bb>/<digest>``."""

    def __init__(self, root: Path) -> None:
        self._root = Path(root)

    def _path_for(self, digest: str) -> Path:
        return self._root / digest[:2] / digest[2:4] / digest

    def _write(self, digest: str, data: bytes) -> None:
        target = self._path_for(digest)
        if target.exists():
            return
        target.parent.mkdir(parents=True, exist_ok=True)
        handle_fd, temp_name = tempfile.mkstemp(dir=target.parent, prefix=".tmp-")
        try:
            with os.fdopen(handle_fd, "wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_name, target)
        except BaseException:
            try:
                os.unlink(temp_name)
            except FileNotFoundError:
                pass
            raise

    async def put(self, data: bytes, content_type: str) -> ArtifactRef:
        digest = hashlib.sha256(data).hexdigest()
        await asyncio.to_thread(self._write, digest, data)
        return ArtifactRef(digest=digest, size=len(data), content_type=content_type)

    async def get(self, ref: ArtifactRef) -> bytes:
        path = self._path_for(ref.digest)
        if not path.exists():
            raise FileNotFoundError(path)
        return _verify(ref.digest, await asyncio.to_thread(path.read_bytes))

    async def exists(self, digest: str) -> bool:
        return self._path_for(digest).exists()


class S3ArtifactStore:
    """S3-compatible object store; boto3 calls run in a worker thread."""

    def __init__(self, bucket: str, client: Any = None, prefix: str = "artifacts/") -> None:
        self._bucket = bucket
        self._client: Any = client if client is not None else boto3.client("s3")
        self._prefix = prefix

    def _key(self, digest: str) -> str:
        return f"{self._prefix}{digest}"

    def _put(self, digest: str, data: bytes, content_type: str) -> str | None:
        try:
            self._client.head_object(Bucket=self._bucket, Key=self._key(digest))
            return None
        except ClientError as exc:
            if not _is_missing(exc):
                raise
        response = self._client.put_object(
            Bucket=self._bucket,
            Key=self._key(digest),
            Body=data,
            ContentType=content_type,
            Metadata={"sha256": digest},
        )
        version_id: str | None = response.get("VersionId")
        return version_id

    async def put(self, data: bytes, content_type: str) -> ArtifactRef:
        digest = hashlib.sha256(data).hexdigest()
        version_id = await asyncio.to_thread(self._put, digest, data, content_type)
        return ArtifactRef(
            digest=digest, size=len(data), content_type=content_type, version_id=version_id
        )

    async def get(self, ref: ArtifactRef) -> bytes:
        def _get() -> bytes:
            response = self._client.get_object(
                Bucket=self._bucket, Key=self._key(ref.digest)
            )
            body: bytes = response["Body"].read()
            return _verify(ref.digest, body)

        return await asyncio.to_thread(_get)

    async def exists(self, digest: str) -> bool:
        def _exists() -> bool:
            try:
                self._client.head_object(Bucket=self._bucket, Key=self._key(digest))
            except ClientError as exc:
                if _is_missing(exc):
                    return False
                raise
            return True

        return await asyncio.to_thread(_exists)
