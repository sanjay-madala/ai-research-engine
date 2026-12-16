"""Runtime wiring for the API service.

Composition root for the slice: builds the Postgres-backed store from the
environment and installs it on ``app.state`` for the request dependencies
(``app/api/deps.py``).

Environment:

- ``DATABASE_URL``: SQLAlchemy async URL of the slice database. Defaults to
  ``postgresql+asyncpg://secondlook:secondlook@localhost:54329/secondlook_a``.
- ``SL_ARTIFACT_DIR``: root of the content-addressed local artefact store.
  Defaults to ``<system temp>/secondlook-artifacts``.
- ``SL_CORPUS_DIR`` (optional): when set, a ``FixtureCorpus`` over that
  directory is exposed at ``app.state.corpus`` for the ingest routes.

Wire it into ``app/main.py`` with::

    from app.runtime import lifespan

    app = FastAPI(title="SecondLook", version="0.1.0", lifespan=lifespan)
"""

from __future__ import annotations

import os
import tempfile
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.ingest.corpus import FixtureCorpus
from app.store.artifacts import LocalFileArtifactStore
from app.store.postgres import PostgresStore

DEFAULT_DATABASE_URL = "postgresql+asyncpg://secondlook:secondlook@localhost:54329/secondlook_a"
DEFAULT_ARTIFACT_DIR = Path(tempfile.gettempdir()) / "secondlook-artifacts"


def database_url_from_env() -> str:
    return os.environ.get("DATABASE_URL", DEFAULT_DATABASE_URL)


def artifact_dir_from_env() -> Path:
    return Path(os.environ.get("SL_ARTIFACT_DIR", str(DEFAULT_ARTIFACT_DIR)))


def build_store_from_env() -> PostgresStore:
    """Build the slice store from ``DATABASE_URL`` and ``SL_ARTIFACT_DIR``."""
    engine = create_async_engine(database_url_from_env())
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    return PostgresStore(
        session_factory,
        artifacts=LocalFileArtifactStore(artifact_dir_from_env()),
        engine=engine,
    )


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Install the store (and optional corpus) for the app's lifetime."""
    store = build_store_from_env()
    app.state.store = store
    corpus_dir = os.environ.get("SL_CORPUS_DIR")
    if corpus_dir:
        app.state.corpus = FixtureCorpus(Path(corpus_dir))
    try:
        yield
    finally:
        await store.dispose()
