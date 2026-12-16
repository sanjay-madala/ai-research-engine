"""Shared API router registry.

Owned by the orchestrator. Slice implementers add their own route module under
app/api/routes/ and report the one-line registration they need; they never edit
this file.
"""

from __future__ import annotations

from fastapi import APIRouter

from app.api.routes import (
    analysis_routes,
    core_routes,
    discovery_routes,
    evidence_routes,
    health,
    ingest_routes,
)

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(core_routes.router)
api_router.include_router(ingest_routes.router)
api_router.include_router(evidence_routes.router)
api_router.include_router(discovery_routes.router)
api_router.include_router(analysis_routes.router)
