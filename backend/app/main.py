from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.api.router import api_router
from app.domain.errors import DomainError
from app.domain.types import ErrorEnvelope


def create_app() -> FastAPI:
    app = FastAPI(title="SecondLook", version="0.1.0")

    @app.exception_handler(DomainError)
    async def domain_error_handler(request: Request, exc: DomainError) -> JSONResponse:
        envelope = ErrorEnvelope(
            code=exc.code,
            message=exc.message,
            field=exc.field,
            retryable=exc.retryable,
        )
        return JSONResponse(status_code=exc.status_code, content=envelope.model_dump())

    app.include_router(api_router, prefix="/v1")
    return app


app = create_app()
