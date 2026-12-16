"""Domain errors and their HTTP mappings (spec section 15)."""

from __future__ import annotations


class DomainError(Exception):
    status_code: int = 422

    def __init__(self, code: str, message: str, field: str | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.field = field

    @property
    def retryable(self) -> bool:
        return self.status_code == 429


class Forbidden(DomainError):
    status_code = 403


class NotFound(DomainError):
    status_code = 404

    def __init__(self, entity: str, entity_id: object) -> None:
        super().__init__("not_found", f"{entity} {entity_id} does not exist")


class Conflict(DomainError):
    status_code = 409


class RevisionConflict(Conflict):
    def __init__(self, entity: str, expected: int, actual: int) -> None:
        super().__init__(
            "revision_conflict",
            f"{entity} revision conflict: expected {expected}, found {actual}",
            field="revision",
        )


class BudgetConflict(Conflict):
    def __init__(self, message: str = "approved budget would be exceeded") -> None:
        super().__init__("budget_conflict", message, field="max_cost_usd")


class InvalidStateTransition(Conflict):
    def __init__(self, entity: str, old: str, new: str) -> None:
        super().__init__("invalid_transition", f"{entity}: {old} -> {new} is not allowed", field="state")


class InvalidScientificInput(DomainError):
    status_code = 422


class RightsDenied(Forbidden):
    def __init__(self, use: str, decision: str) -> None:
        super().__init__(
            "rights_denied",
            f"use '{use}' is {decision}; unknown blocks the affected use",
            field="rights",
        )


class Throttled(DomainError):
    status_code = 429
