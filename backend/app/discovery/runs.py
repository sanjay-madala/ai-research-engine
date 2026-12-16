"""Discovery-run request validation and token forecast (spec sections 15, 16.1)."""

from __future__ import annotations

import uuid

from pydantic import BaseModel, Field

from app.domain.errors import InvalidScientificInput
from app.domain.types import Arm, Mode, Snapshot, StrategyName

TOKEN_PRICE_USD = 0.000004
BASE_TOKENS = 2500
TOKENS_PER_LIMIT = 1500
TOKENS_PER_STRATEGY = 750


class DiscoveryRunRequest(BaseModel):
    snapshot_id: uuid.UUID
    mode: Mode
    arm: Arm
    strategies: tuple[StrategyName, ...] = Field(min_length=1)
    model_policy: str = Field(min_length=1)
    limit: int = Field(default=10, ge=1, le=25)
    max_cost_usd: float = Field(ge=0)
    allow_live_search: bool = False
    seed: int = 0


def forecast_tokens(request: DiscoveryRunRequest) -> int:
    return (
        BASE_TOKENS
        + TOKENS_PER_LIMIT * request.limit
        + TOKENS_PER_STRATEGY * len(request.strategies)
    )


def forecast_usd(request: DiscoveryRunRequest) -> float:
    return round(forecast_tokens(request) * TOKEN_PRICE_USD, 6)


def validate_run_request(request: DiscoveryRunRequest, snapshot: Snapshot) -> None:
    if snapshot.mode is Mode.HISTORICAL_REPLAY and request.allow_live_search:
        raise InvalidScientificInput(
            "live_search_in_replay",
            "live search is not allowed against a replay snapshot",
            field="allow_live_search",
        )
    if snapshot.mode is Mode.HISTORICAL_REPLAY and snapshot.sealed_at is None:
        raise InvalidScientificInput(
            "snapshot_unsealed",
            "a run against a replay snapshot requires the snapshot to be sealed",
            field="snapshot_id",
        )
    if request.mode is not snapshot.mode:
        raise InvalidScientificInput(
            "mode_snapshot_mismatch",
            f"request mode {request.mode.value} does not match snapshot mode {snapshot.mode.value}",
            field="mode",
        )
