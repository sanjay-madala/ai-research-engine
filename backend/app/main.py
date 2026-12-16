from __future__ import annotations

import os
import uuid

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.router import api_router
from app.domain.errors import DomainError
from app.domain.types import ErrorEnvelope
from app.runtime import lifespan


def _trace_id(request: Request) -> str | None:
    return getattr(request.state, "trace_id", None)


def create_app() -> FastAPI:
    app = FastAPI(title="SecondLook", version="0.1.0", lifespan=lifespan)
    origins = [
        origin.strip()
        for origin in os.environ.get("SL_CORS_ORIGINS", "http://localhost:5173").split(",")
        if origin.strip()
    ]
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["X-Actor", "X-Role", "Idempotency-Key", "If-Match-Revision", "Content-Type"],
    )

    @app.middleware("http")
    async def trace_middleware(request: Request, call_next):  # type: ignore[no-untyped-def]
        request.state.trace_id = request.headers.get("X-Trace-Id") or uuid.uuid4().hex
        response = await call_next(request)
        response.headers["X-Trace-Id"] = request.state.trace_id
        return response

    @app.exception_handler(DomainError)
    async def domain_error_handler(request: Request, exc: DomainError) -> JSONResponse:
        envelope = ErrorEnvelope(
            code=exc.code,
            message=exc.message,
            field=exc.field,
            retryable=exc.retryable,
            trace_id=_trace_id(request),
        )
        return JSONResponse(status_code=exc.status_code, content=envelope.model_dump())

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        first = exc.errors()[0] if exc.errors() else {}
        location = [str(part) for part in first.get("loc", ())]
        envelope = ErrorEnvelope(
            code="invalid_request",
            message=str(first.get("msg", "request validation failed")),
            field=".".join(location) or None,
            trace_id=_trace_id(request),
        )
        return JSONResponse(status_code=422, content=envelope.model_dump())

    app.include_router(api_router, prefix="/v1")
    return app


app = create_app()
