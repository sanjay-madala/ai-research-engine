from __future__ import annotations

import uuid
from collections.abc import AsyncIterator

import pytest
from httpx import ASGITransport, AsyncClient

from app.main import create_app
from tests.support.memory_store import InMemoryStore


@pytest.fixture
def memory_store() -> InMemoryStore:
    return InMemoryStore.create()


@pytest.fixture
async def client(memory_store: InMemoryStore) -> AsyncIterator[AsyncClient]:
    app = create_app()
    app.state.store = memory_store
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as http_client:
        yield http_client


@pytest.fixture
def project_id() -> uuid.UUID:
    return uuid.uuid4()


@pytest.fixture
def auth_headers() -> dict[str, str]:
    return {"X-Actor": "test-actor", "X-Role": "curator", "Idempotency-Key": "test-key"}
