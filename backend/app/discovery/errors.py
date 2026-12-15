"""Discovery-slice errors (mapped by the shared DomainError handler)."""

from __future__ import annotations

from app.domain.errors import DomainError


class NotFound(DomainError):
    status_code = 404

    def __init__(self, message: str = "resource not found", field: str | None = None) -> None:
        super().__init__("not_found", message, field=field)
