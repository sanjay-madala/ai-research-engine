"""Opt-in smoke tests against the real arXiv and OpenAlex APIs.

Recorded payloads remain the default test path; these run only with
``SL_LIVE=1`` and prove that the live wiring speaks to the real endpoints.
"""

from __future__ import annotations

import os

import pytest

from app.ingest.arxiv import ArxivAdapter
from app.ingest.http import LiveSourceSettings, RateLimit
from app.ingest.http_client import HttpxFetcher
from app.ingest.openalex import OpenAlexAdapter

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(
        os.environ.get("SL_LIVE") != "1",
        reason="live network tests are opt-in via SL_LIVE=1",
    ),
]


async def test_arxiv_live_fetch_resolves_a_specific_version() -> None:
    settings = LiveSourceSettings.from_env()
    fetcher = HttpxFetcher(
        settings,
        rate_limits={"export.arxiv.org": RateLimit(requests_per_second=1 / 3, burst=1)},
    )
    adapter = ArxivAdapter(None, fetcher=fetcher, settings=settings)
    try:
        raw = await adapter.fetch_version("1706.03762", "v1")
        record = await adapter.normalize(raw)
    finally:
        fetcher.close()

    assert raw.revision == "v1"
    assert record.external_id == "1706.03762"
    assert record.fields["version_suffix"] == "v1"
    assert record.public_time is not None
    assert record.public_time.tzinfo is not None
    assert record.title


def test_openalex_live_title_lookup_records_the_query() -> None:
    settings = LiveSourceSettings.from_env()
    fetcher = HttpxFetcher(
        settings,
        rate_limits={"api.openalex.org": RateLimit(requests_per_second=10.0, burst=5)},
    )
    adapter = OpenAlexAdapter(
        None,
        fetcher=fetcher,
        settings=settings,
        mailto=os.environ.get("SL_CONTACT_EMAIL"),
    )
    try:
        match = adapter.lookup(title="Attention is all you need")
    finally:
        fetcher.close()

    assert match.work_id
    assert match.matched_by == ("title",)
    assert adapter.last_retrieval().query == "search:Attention is all you need"
