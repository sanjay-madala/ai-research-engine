"""Analysis workspace routes (slice A1; docs/contracts/api-contract.md, R23).

Registration (orchestrator applies in ``app/api/router.py``):
``api_router.include_router(analysis_routes.router)``

The workspace reads exported artefacts from ``SL_ANALYSIS_DIR``. Only QA has a
side effect (the ledger reservation for the model call), so it is the only
route requiring a non-reader role. ``max_cost_usd`` defaults to 1.0 USD for the
UI; QA also accepts an optional ``Idempotency-Key`` and, when given, replays the
stored answer through the shared atomic ``run_once`` instead of paying twice.
"""

from __future__ import annotations

import os
import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Header, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from app.analysis.workspace import (
    MODEL_KEY_ENV,
    AnalysisWorkspace,
    QAResult,
    analysis_dir_from_env,
    gateway_from_env,
)
from app.api.deps import get_actor, get_role, get_store, require_role
from app.domain.errors import InvalidScientificInput, NotFound
from app.domain.types import Role
from app.shared.idempotency import IdempotencyRecord, canonical_request_digest
from app.store.base import Store
from app.workspace.base import ModelGateway

router = APIRouter(prefix="/projects/{project_id}", tags=["analysis"])

READ_ROLES = frozenset(Role)
QA_ROLES = frozenset(
    {
        Role.RESEARCH_DIRECTOR,
        Role.CURATOR,
        Role.SCIENTIST,
        Role.RESEARCH_ENGINEER,
        Role.INDEPENDENT_EVALUATOR,
        Role.OPERATOR,
    }
)
DEFAULT_MAX_COST_USD = 1.0


def get_analysis_workspace(request: Request) -> AnalysisWorkspace:
    """One workspace per app: the artefact index is built once and cached."""
    workspace = getattr(request.app.state, "analysis_workspace", None)
    if workspace is None:
        workspace = AnalysisWorkspace(analysis_dir_from_env())
        request.app.state.analysis_workspace = workspace
    return workspace


def get_analysis_gateway(request: Request) -> ModelGateway | None:
    """The QA gateway, or None when no model key is configured (R19, R23)."""
    if not os.environ.get(MODEL_KEY_ENV):
        return None
    injected: ModelGateway | None = getattr(request.app.state, "analysis_gateway", None)
    if injected is not None:
        return injected
    return gateway_from_env()


ActorDep = Annotated[str, Depends(get_actor)]
RoleDep = Annotated[Role, Depends(get_role)]
StoreDep = Annotated[Store, Depends(get_store)]
WorkspaceDep = Annotated[AnalysisWorkspace, Depends(get_analysis_workspace)]
GatewayDep = Annotated[ModelGateway | None, Depends(get_analysis_gateway)]


class DossierItem(BaseModel):
    rank: int
    forum: str
    title: str
    year: int
    weight: float
    codes: list[str]
    snippet: str


class FacetCounts(BaseModel):
    years: dict[int, int]
    codes: dict[str, int]


class DossierPageResponse(BaseModel):
    items: list[DossierItem]
    next_cursor: str | None
    facets: FacetCounts


class DossierDetailResponse(BaseModel):
    rank: int
    forum: str
    markdown: str


class QAEvidenceItem(BaseModel):
    rank: int
    forum: str
    title: str
    excerpt: str


class QAUsage(BaseModel):
    input_tokens: int
    output_tokens: int
    cost_usd: float


class QAResponse(BaseModel):
    status: Literal["answered", "evidence_only"]
    answer: str | None
    reason: str | None
    evidence: list[QAEvidenceItem]
    usage: QAUsage | None


class QARequestBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: str
    max_context_items: int = Field(default=8, ge=1, le=100)
    max_cost_usd: float = Field(default=DEFAULT_MAX_COST_USD, gt=0, allow_inf_nan=False)


def _qa_response(result: QAResult) -> QAResponse:
    return QAResponse(
        status=result.status,
        answer=result.answer,
        reason=result.reason,
        evidence=[
            QAEvidenceItem(
                rank=evidence.rank,
                forum=evidence.forum,
                title=evidence.title,
                excerpt=evidence.excerpt,
            )
            for evidence in result.evidence
        ],
        usage=(
            None
            if result.usage is None
            else QAUsage(
                input_tokens=result.usage.input_tokens,
                output_tokens=result.usage.output_tokens,
                cost_usd=result.usage.cost_usd,
            )
        ),
    )


@router.get("/analysis/report")
async def read_analysis_report(
    project_id: uuid.UUID,
    actor: ActorDep,
    role: RoleDep,
    workspace: WorkspaceDep,
) -> dict[str, Any]:
    require_role(role, READ_ROLES)
    return {"report": workspace.report()}


@router.get("/analysis/dossiers", response_model=DossierPageResponse)
async def list_analysis_dossiers(
    project_id: uuid.UUID,
    actor: ActorDep,
    role: RoleDep,
    workspace: WorkspaceDep,
    query: Annotated[str | None, Query()] = None,
    year: Annotated[int | None, Query()] = None,
    code: Annotated[str | None, Query()] = None,
    cursor: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> DossierPageResponse:
    require_role(role, READ_ROLES)
    page = workspace.search(query=query, year=year, code=code, cursor=cursor, limit=limit)
    return DossierPageResponse(
        items=[
            DossierItem(
                rank=match.dossier.rank,
                forum=match.dossier.forum,
                title=match.dossier.title,
                year=match.dossier.year,
                weight=match.dossier.weight,
                codes=list(match.dossier.codes),
                snippet=match.snippet,
            )
            for match in page.items
        ],
        next_cursor=page.next_cursor,
        facets=FacetCounts(years=page.years, codes=page.codes),
    )


@router.get("/analysis/dossiers/{rank}", response_model=DossierDetailResponse)
async def read_analysis_dossier(
    project_id: uuid.UUID,
    rank: int,
    actor: ActorDep,
    role: RoleDep,
    workspace: WorkspaceDep,
) -> DossierDetailResponse:
    require_role(role, READ_ROLES)
    dossier = workspace.get(rank)
    if dossier is None:
        raise NotFound("dossier", rank)
    return DossierDetailResponse(
        rank=dossier.rank, forum=dossier.forum, markdown=dossier.markdown
    )


@router.post("/analysis/qa", response_model=QAResponse)
async def ask_analysis_question(
    project_id: uuid.UUID,
    body: QARequestBody,
    actor: ActorDep,
    role: RoleDep,
    store: StoreDep,
    workspace: WorkspaceDep,
    gateway: GatewayDep,
    idempotency_key: Annotated[str | None, Header()] = None,
) -> QAResponse:
    require_role(role, QA_ROLES)
    question = body.question.strip()
    if not question:
        raise InvalidScientificInput(
            "invalid_question", "question must not be empty", field="question"
        )

    async def action() -> dict[str, object]:
        result = await workspace.answer_question(
            project_id=project_id,
            actor=actor,
            question=question,
            max_context_items=body.max_context_items,
            max_cost_usd=body.max_cost_usd,
            ledger=store.ledger,
            gateway=gateway,
        )
        return _qa_response(result).model_dump(mode="json")

    if idempotency_key is None:
        return QAResponse.model_validate(await action())
    record = IdempotencyRecord(
        project_id=project_id,
        key=idempotency_key,
        request_digest=canonical_request_digest(
            {
                "question": question,
                "max_context_items": body.max_context_items,
                "max_cost_usd": body.max_cost_usd,
            }
        ),
        response={},
    )
    stored = await store.idempotency.run_once(record, action)
    return QAResponse.model_validate(stored)
