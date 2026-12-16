"""Discovery-slice errors (mapped by the shared DomainError handler).

``NotFound`` follows the same convention as the other slices: a plain
``DomainError`` subclass with status 404, constructed as
``NotFound("not_found", message, field=...)``.
"""

from __future__ import annotations

from app.domain.errors import DomainError


class NotFound(DomainError):
    status_code = 404
