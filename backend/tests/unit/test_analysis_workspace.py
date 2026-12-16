"""Analysis workspace API (slice A1; api-contract.md, R23).

Covers the artefact index, search/filters/facets/cursor, the dossier detail
404, and the QA pipeline: evidence-only without a key, budget conflict with a
fake ledger, and an answered call through the fake gateway.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

from app.analysis.workspace import AnalysisWorkspace
from app.api.routes import analysis_routes
from app.main import create_app
from app.workspace.base import ModelGateway, TaskResponse, Usage
from app.workspace.gateway import FakeGateway
from tests.support.memory_store import InMemoryStore

READ_HEADERS = {"X-Actor": "reader-1", "X-Role": "reader"}
QA_HEADERS = {"X-Actor": "curator-1", "X-Role": "curator"}
MODEL_KEY = "SL_MODEL_API_KEY"

REPORT: dict[str, object] = {
    "generated_at": "2026-12-16T00:00:00Z",
    "total_papers": 3,
    "papers_with_reviews": 3,
    "reviews_total": 12,
    "by_year": {"2025": 2, "2024": 1},
    "by_objection": [{"code": "BASE", "count": 5}],
    "top": [],
}


@dataclass(frozen=True)
class DossierSpec:
    rank: int
    forum: str
    title: str
    year: int
    weight: float
    codes: tuple[str, ...]
    body: str


SPECS = (
    DossierSpec(
        rank=1,
        forum="forum-alpha",
        title="Sparse attention for long documents",
        year=2025,
        weight=4.5,
        codes=("STAT", "GEN"),
        body="We study sparse attention on long sequences.",
    ),
    DossierSpec(
        rank=2,
        forum="forum-beta",
        title="Robust transformers under distribution shift",
        year=2024,
        weight=3.0,
        codes=("BASE",),
        body="Distribution shift breaks transformer accuracy.",
    ),
    DossierSpec(
        rank=3,
        forum="forum-gamma",
        title="Sparse retrieval with dense baselines",
        year=2025,
        weight=1.5,
        codes=("BASE", "COST"),
        body="A retrieval study comparing sparse indexes.",
    ),
)


def _render(spec: DossierSpec) -> str:
    objections = "\n\n".join(
        f"### {position}. {code}\n\n"
        "- status: checked\n"
        "- severity: 2, agreement: 1, confidence: 2 (weight 1.67)\n"
        f"- source note: review-{position}#issue-{position}"
        for position, code in enumerate(spec.codes, start=1)
    )
    return (
        f"# {spec.rank}. {spec.title}\n\n"
        f"- forum: {spec.forum}\n"
        f"- openreview: https://openreview.net/forum?id={spec.forum}\n"
        f"- year: {spec.year}\n"
        f"- venue: ICLR {spec.year}\n"
        f"- weight: {spec.weight:.2f}\n"
        f"- unresolved objections: {len(spec.codes)}\n\n"
        "## Abstract\n\n"
        f"> {spec.body}\n\n"
        "## Objections\n\n"
        f"{objections}\n"
    )


@pytest.fixture
def analysis_dir(tmp_path: Path) -> Path:
    for spec in SPECS:
        (tmp_path / f"dossier-{spec.rank}-{spec.forum}.md").write_text(_render(spec))
    (tmp_path / "report.json").write_text(json.dumps(REPORT) + "\n")
    return tmp_path


@asynccontextmanager
async def _analysis_client(
    store: InMemoryStore,
    directory: Path,
    gateway: ModelGateway | None = None,
) -> AsyncIterator[AsyncClient]:
    app = create_app()
    app.include_router(analysis_routes.router, prefix="/v1")
    app.state.store = store
    app.state.analysis_workspace = AnalysisWorkspace(directory)
    if gateway is not None:
        app.state.analysis_gateway = gateway
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


def _qa_url(project_id: uuid.UUID) -> str:
    return f"/v1/projects/{project_id}/analysis/qa"


def _answer(citations: list[str]) -> TaskResponse:
    payload = {"answer": "Sparse attention dominates the top dossiers.", "citations": citations}
    return TaskResponse(
        text=json.dumps(payload),
        structured=payload,
        usage=Usage(input_tokens=120, output_tokens=30, cost_usd=0.45),
        model_revision="fake-1",
    )


def test_workspace_indexes_report_and_dossier_headers(analysis_dir: Path) -> None:
    workspace = AnalysisWorkspace(analysis_dir)

    assert workspace.report()["total_papers"] == 3
    assert [dossier.rank for dossier in workspace.dossiers()] == [1, 2, 3]
    first = workspace.get(1)
    assert first is not None
    assert first.forum == "forum-alpha"
    assert first.title == "Sparse attention for long documents"
    assert first.year == 2025
    assert first.weight == pytest.approx(4.5)
    assert first.codes == ("STAT", "GEN")


def test_search_is_case_insensitive_token_matching(analysis_dir: Path) -> None:
    workspace = AnalysisWorkspace(analysis_dir)

    page = workspace.search(query="SPARSE")

    assert [match.dossier.rank for match in page.items] == [1, 3]


def test_search_requires_every_query_token(analysis_dir: Path) -> None:
    workspace = AnalysisWorkspace(analysis_dir)

    page = workspace.search(query="sparse attention")

    assert [match.dossier.rank for match in page.items] == [1]


def test_year_and_code_are_exact_filters(analysis_dir: Path) -> None:
    workspace = AnalysisWorkspace(analysis_dir)

    by_year = workspace.search(year=2025)
    by_code = workspace.search(code="BASE")

    assert [match.dossier.rank for match in by_year.items] == [1, 3]
    assert [match.dossier.rank for match in by_code.items] == [2, 3]


def test_facets_count_the_filtered_set(analysis_dir: Path) -> None:
    workspace = AnalysisWorkspace(analysis_dir)

    page = workspace.search(query="sparse")

    assert page.years == {2025: 2}
    assert page.codes == {"GEN": 1, "STAT": 1, "BASE": 1, "COST": 1}


def test_pagination_uses_the_last_rank_as_cursor(analysis_dir: Path) -> None:
    workspace = AnalysisWorkspace(analysis_dir)

    first = workspace.search(limit=2)
    second = workspace.search(cursor=first.next_cursor, limit=2)

    assert [match.dossier.rank for match in first.items] == [1, 2]
    assert first.next_cursor == "2"
    assert [match.dossier.rank for match in second.items] == [3]
    assert second.next_cursor is None


def test_unknown_cursor_is_invalid() -> None:
    from app.domain.errors import InvalidScientificInput

    workspace = AnalysisWorkspace(Path("/nonexistent-analysis-dir"))
    with pytest.raises(InvalidScientificInput):
        workspace.search(cursor="not-a-rank")


async def test_report_route_returns_the_exported_json(
    analysis_dir: Path, memory_store: InMemoryStore
) -> None:
    async with _analysis_client(memory_store, analysis_dir) as client:
        response = await client.get(
            f"/v1/projects/{uuid.uuid4()}/analysis/report", headers=READ_HEADERS
        )

    assert response.status_code == 200
    assert response.json()["report"]["total_papers"] == 3


async def test_report_route_is_not_found_without_report_json(
    analysis_dir: Path, memory_store: InMemoryStore
) -> None:
    (analysis_dir / "report.json").unlink()
    async with _analysis_client(memory_store, analysis_dir) as client:
        response = await client.get(
            f"/v1/projects/{uuid.uuid4()}/analysis/report", headers=READ_HEADERS
        )

    assert response.status_code == 404
    assert response.json()["code"] == "not_found"


async def test_dossiers_route_pages_filters_and_counts_facets(
    analysis_dir: Path, memory_store: InMemoryStore
) -> None:
    async with _analysis_client(memory_store, analysis_dir) as client:
        url = f"/v1/projects/{uuid.uuid4()}/analysis/dossiers"
        first = await client.get(url, headers=READ_HEADERS, params={"limit": 2})
        filtered = await client.get(
            url, headers=READ_HEADERS, params={"query": "sparse", "year": 2025}
        )

    body = first.json()
    assert [item["rank"] for item in body["items"]] == [1, 2]
    assert body["next_cursor"] == "2"
    assert body["facets"]["years"] == {"2024": 1, "2025": 2}

    narrowed = filtered.json()
    assert [item["rank"] for item in narrowed["items"]] == [1, 3]
    assert narrowed["facets"]["codes"] == {"BASE": 1, "COST": 1, "GEN": 1, "STAT": 1}


async def test_dossier_route_returns_markdown_and_404_for_unknown_rank(
    analysis_dir: Path, memory_store: InMemoryStore
) -> None:
    async with _analysis_client(memory_store, analysis_dir) as client:
        url = f"/v1/projects/{uuid.uuid4()}/analysis/dossiers"
        found = await client.get(f"{url}/1", headers=READ_HEADERS)
        missing = await client.get(f"{url}/99", headers=READ_HEADERS)

    assert found.status_code == 200
    body = found.json()
    assert body["rank"] == 1
    assert body["forum"] == "forum-alpha"
    assert "# 1. Sparse attention for long documents" in body["markdown"]

    assert missing.status_code == 404
    assert missing.json()["code"] == "not_found"


async def test_reader_may_read_every_get_route(
    analysis_dir: Path, memory_store: InMemoryStore
) -> None:
    async with _analysis_client(memory_store, analysis_dir) as client:
        base = f"/v1/projects/{uuid.uuid4()}/analysis"
        responses = [
            await client.get(f"{base}/report", headers=READ_HEADERS),
            await client.get(f"{base}/dossiers", headers=READ_HEADERS),
            await client.get(f"{base}/dossiers/2", headers=READ_HEADERS),
        ]

    assert [response.status_code for response in responses] == [200, 200, 200]


async def test_qa_without_a_model_key_is_evidence_only(
    analysis_dir: Path, memory_store: InMemoryStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(MODEL_KEY, raising=False)
    async with _analysis_client(memory_store, analysis_dir) as client:
        response = await client.post(
            _qa_url(uuid.uuid4()),
            headers=QA_HEADERS,
            json={"question": "sparse attention", "max_cost_usd": 1.0},
        )

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "evidence_only"
    assert body["reason"] == "model_gateway_unavailable"
    assert body["answer"] is None
    assert body["usage"] is None
    assert [item["rank"] for item in body["evidence"]] == [1, 3]


async def test_qa_budget_conflict_when_the_ceiling_is_exceeded(
    analysis_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(MODEL_KEY, "test-key")
    store = InMemoryStore.create(ceiling_usd=0.01)
    gateway = FakeGateway([_answer(["1"])])
    async with _analysis_client(store, analysis_dir, gateway=gateway) as client:
        response = await client.post(
            _qa_url(uuid.uuid4()),
            headers=QA_HEADERS,
            json={"question": "sparse attention", "max_cost_usd": 1.0},
        )

    assert response.status_code == 409
    assert response.json()["code"] == "budget_conflict"
    assert gateway.calls == []
    assert store.ledger.reservations == {}


async def test_qa_answered_through_the_gateway_settles_usage(
    analysis_dir: Path, memory_store: InMemoryStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(MODEL_KEY, "test-key")
    gateway = FakeGateway([_answer(["1"])])
    async with _analysis_client(memory_store, analysis_dir, gateway=gateway) as client:
        response = await client.post(
            _qa_url(uuid.uuid4()),
            headers=QA_HEADERS,
            json={"question": "sparse attention", "max_cost_usd": 2.0},
        )

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "answered"
    assert body["answer"] == "Sparse attention dominates the top dossiers."
    assert body["reason"] is None
    assert body["usage"] == {"input_tokens": 120, "output_tokens": 30, "cost_usd": 0.45}
    assert [item["rank"] for item in body["evidence"]] == [1, 3]

    assert len(gateway.calls) == 1
    assert "sparse attention" in gateway.calls[0].prompt
    assert memory_store.ledger.reservations == {}
    assert list(memory_store.ledger.settled.values()) == [0.45]


async def test_qa_max_cost_usd_defaults_to_one_dollar(
    analysis_dir: Path, memory_store: InMemoryStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(MODEL_KEY, "test-key")
    gateway = FakeGateway([_answer(["1"])])
    async with _analysis_client(memory_store, analysis_dir, gateway=gateway) as client:
        response = await client.post(
            _qa_url(uuid.uuid4()),
            headers=QA_HEADERS,
            json={"question": "sparse attention"},
        )

    assert response.status_code == 200
    assert list(memory_store.ledger.settled.values()) == [0.45]


async def test_qa_never_returns_an_unverified_citation(
    analysis_dir: Path, memory_store: InMemoryStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(MODEL_KEY, "test-key")
    gateway = FakeGateway([_answer(["99"])])
    async with _analysis_client(memory_store, analysis_dir, gateway=gateway) as client:
        response = await client.post(
            _qa_url(uuid.uuid4()),
            headers=QA_HEADERS,
            json={"question": "sparse attention", "max_cost_usd": 1.0},
        )

    assert response.status_code == 422
    assert response.json()["code"] == "unverified_references"


async def test_qa_replay_with_the_same_key_calls_the_model_once(
    analysis_dir: Path, memory_store: InMemoryStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(MODEL_KEY, "test-key")
    gateway = FakeGateway([_answer(["1"])])
    headers = {**QA_HEADERS, "Idempotency-Key": "qa-replay"}
    payload = {"question": "sparse attention", "max_cost_usd": 1.0}
    project_id = uuid.uuid4()
    async with _analysis_client(memory_store, analysis_dir, gateway=gateway) as client:
        first = await client.post(_qa_url(project_id), headers=headers, json=payload)
        second = await client.post(_qa_url(project_id), headers=headers, json=payload)

    assert first.status_code == second.status_code == 200
    assert first.json() == second.json()
    assert len(gateway.calls) == 1


async def test_qa_requires_a_non_reader_role(
    analysis_dir: Path, memory_store: InMemoryStore
) -> None:
    async with _analysis_client(memory_store, analysis_dir) as client:
        response = await client.post(
            _qa_url(uuid.uuid4()),
            headers=READ_HEADERS,
            json={"question": "sparse attention", "max_cost_usd": 1.0},
        )

    assert response.status_code == 403
    assert response.json()["code"] == "role_denied"


async def test_qa_rejects_an_empty_question(
    analysis_dir: Path, memory_store: InMemoryStore
) -> None:
    async with _analysis_client(memory_store, analysis_dir) as client:
        response = await client.post(
            _qa_url(uuid.uuid4()),
            headers=QA_HEADERS,
            json={"question": "   ", "max_cost_usd": 1.0},
        )

    assert response.status_code == 422
    assert response.json()["code"] == "invalid_question"
