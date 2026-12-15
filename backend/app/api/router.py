"""Shared API router registry.

Owned by the orchestrator. Slice implementers add their own route module under
app/api/routes/ and report the one-line registration they need; they never edit
this file.
"""

from __future__ import annotations

from fastapi import APIRouter

from app.api.routes import health

api_router = APIRouter()
api_router.include_router(health.router)
