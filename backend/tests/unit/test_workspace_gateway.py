from __future__ import annotations

import json
import os
from datetime import date

import httpx
import pytest
import respx

from app.workspace.base import (
    ModelRegistration,
    RegisteredTokenizer,
    TaskRequest,
    TaskResponse,
    UnknownReference,
    Usage,
)
from app.workspace.gateway import (
    PRICE_TABLE,
    FakeGateway,
    GatewayAuthError,
    GatewayError,
    GatewayHTTPError,
    GatewayRateLimitError,
    MissingAPIKey,
    OpenAICompatibleGateway,
    SchemaViolation,
    UnapprovedModel,
    UnknownPriceVersion,
    price_for,
    verify_structured_references,
)

BASE_URL = "https://models.example.test/v1"
ENDPOINT = f"{BASE_URL}/chat/completions"

CLAIMS_SCHEMA: dict[str, object] = {
    "type": "object",
    "properties": {"claims": {"type": "array", "items": {"type": "string"}}},
    "required": ["claims"],
    "additionalProperties": False,
}


def _registration(
    *, approved: bool = True, price_version: str = "2026-12-01"
) -> ModelRegistration:
    return ModelRegistration(
        provider="openai-compatible",
        model_id="research-model-1",
        revision="2026-11-01",
        advertised_context=128_000,
        usable_input=120_000,
        max_output=8_192,
        tokenizer=RegisteredTokenizer(name="char-ratio", kind="heuristic"),
        release_date=date(2026, 11, 1),
        training_cutoff=date(2026, 6, 1),
        price_version=price_version,
        approved=approved,
    )


def _gateway(**overrides: object) -> OpenAICompatibleGateway:
    options: dict[str, object] = {
        "base_url": BASE_URL,
        "api_key": "test-key",
        "sleep": lambda seconds: None,
    }
    options.update(overrides)
    return OpenAICompatibleGateway(_registration(), **options)  # type: ignore[arg-type]


def _completion(
    content: str = "ok", *, prompt_tokens: int = 120, completion_tokens: int = 30
) -> dict[str, object]:
    return {
        "id": "chatcmpl-1",
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": content},
                "finish_reason": "stop",
            }
        ],
        "usage": {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": prompt_tokens + completion_tokens,
        },
    }


def _request(schema: dict[str, object] | None = None) -> TaskRequest:
    return TaskRequest(
        task="reviewer",
        model_policy="approved-replay-v1",
        prompt="Summarise the claim.",
        response_schema=schema,
    )


@respx.mock
def test_completion_maps_usage_and_cost_from_the_price_table() -> None:
    route = respx.post(ENDPOINT).mock(
        return_value=httpx.Response(200, json=_completion(prompt_tokens=120, completion_tokens=30))
    )

    response = _gateway().complete(_request())

    assert response.text == "ok"
    assert response.structured is None
    assert response.usage.input_tokens == 120
    assert response.usage.output_tokens == 30
    price = PRICE_TABLE["2026-12-01"]
    expected = (120 * price.input_per_million + 30 * price.output_per_million) / 1_000_000
    assert response.usage.cost_usd == pytest.approx(expected)
    assert response.model_revision == "2026-11-01"

    body = json.loads(route.calls[0].request.content)
    assert body["model"] == "research-model-1"
    assert body["max_tokens"] == 1024
    assert body["temperature"] == 0.0
    assert body["messages"][-1]["content"] == "Summarise the claim."
    assert "response_format" not in body


@respx.mock
def test_json_response_format_is_requested_when_a_schema_is_set() -> None:
    route = respx.post(ENDPOINT).mock(
        return_value=httpx.Response(200, json=_completion('{"claims": ["claim-1"]}'))
    )

    response = _gateway().complete(_request(CLAIMS_SCHEMA))

    assert response.structured == {"claims": ["claim-1"]}
    body = json.loads(route.calls[0].request.content)
    assert body["response_format"] == {"type": "json_object"}


@respx.mock
def test_rate_limit_is_retried_then_succeeds() -> None:
    route = respx.post(ENDPOINT).mock(
        side_effect=[httpx.Response(429), httpx.Response(200, json=_completion())]
    )

    response = _gateway().complete(_request())

    assert response.text == "ok"
    assert route.call_count == 2


@respx.mock
def test_server_error_is_retried_then_succeeds() -> None:
    route = respx.post(ENDPOINT).mock(
        side_effect=[httpx.Response(503), httpx.Response(200, json=_completion())]
    )

    _gateway().complete(_request())

    assert route.call_count == 2


@respx.mock
def test_rate_limit_exhausts_retries_with_a_clear_error() -> None:
    route = respx.post(ENDPOINT).mock(return_value=httpx.Response(429))

    with pytest.raises(GatewayRateLimitError):
        _gateway().complete(_request())

    assert route.call_count == 3


@respx.mock
def test_auth_error_is_not_retried() -> None:
    route = respx.post(ENDPOINT).mock(return_value=httpx.Response(401))

    with pytest.raises(GatewayAuthError):
        _gateway().complete(_request())

    assert route.call_count == 1


@respx.mock
def test_client_error_is_not_retried() -> None:
    route = respx.post(ENDPOINT).mock(return_value=httpx.Response(400))

    with pytest.raises(GatewayHTTPError) as error:
        _gateway().complete(_request())

    assert error.value.status_code == 400
    assert route.call_count == 1


@respx.mock
def test_missing_api_key_raises_before_any_http_call(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SL_MODEL_API_KEY", raising=False)
    route = respx.post(ENDPOINT).mock(return_value=httpx.Response(200, json=_completion()))

    with pytest.raises(MissingAPIKey):
        _gateway(api_key=None).complete(_request())

    assert route.call_count == 0


@respx.mock
def test_api_key_is_read_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SL_MODEL_API_KEY", "env-key")
    route = respx.post(ENDPOINT).mock(return_value=httpx.Response(200, json=_completion()))

    _gateway(api_key=None).complete(_request())

    assert route.calls[0].request.headers["Authorization"] == "Bearer env-key"


def test_unapproved_registration_raises() -> None:
    gateway = OpenAICompatibleGateway(
        _registration(approved=False), base_url=BASE_URL, api_key="test-key"
    )

    with pytest.raises(UnapprovedModel):
        gateway.complete(_request())


@respx.mock
def test_schema_violation_is_rejected() -> None:
    respx.post(ENDPOINT).mock(
        return_value=httpx.Response(200, json=_completion('{"claims": [1]}'))
    )

    with pytest.raises(SchemaViolation):
        _gateway().complete(_request(CLAIMS_SCHEMA))


@respx.mock
def test_non_json_output_is_rejected_when_a_schema_is_set() -> None:
    respx.post(ENDPOINT).mock(return_value=httpx.Response(200, json=_completion("not json")))

    with pytest.raises(SchemaViolation):
        _gateway().complete(_request(CLAIMS_SCHEMA))


@respx.mock
def test_missing_usage_is_rejected_instead_of_being_invented() -> None:
    body = {"choices": [{"message": {"content": "ok"}}]}
    respx.post(ENDPOINT).mock(return_value=httpx.Response(200, json=body))

    with pytest.raises(GatewayError):
        _gateway().complete(_request())


@respx.mock
def test_unregistered_price_version_raises() -> None:
    respx.post(ENDPOINT).mock(return_value=httpx.Response(200, json=_completion()))
    gateway = OpenAICompatibleGateway(
        _registration(price_version="not-a-version"), base_url=BASE_URL, api_key="test-key"
    )

    with pytest.raises(UnknownPriceVersion):
        gateway.complete(_request())


def test_price_for_rejects_an_unknown_version() -> None:
    with pytest.raises(UnknownPriceVersion):
        price_for("not-a-version", 10, 10)


def test_fabricated_reference_is_rejected() -> None:
    with pytest.raises(UnknownReference):
        verify_structured_references(
            {"claims": ["claim-1", "claim-99"], "objections": ["crit-1"]},
            {"claim-1", "crit-1"},
        )


def test_known_references_pass() -> None:
    verify_structured_references(
        {"claims": ["claim-1"], "objections": ["crit-1"]}, {"claim-1", "crit-1"}
    )


@respx.mock
def test_complete_checked_rejects_a_fabricated_id_from_the_model() -> None:
    respx.post(ENDPOINT).mock(
        return_value=httpx.Response(200, json=_completion('{"claims": ["claim-1", "claim-99"]}'))
    )

    with pytest.raises(UnknownReference):
        _gateway().complete_checked(_request(CLAIMS_SCHEMA), allowed_references={"claim-1"})


@respx.mock
def test_complete_checked_accepts_resolvable_ids() -> None:
    respx.post(ENDPOINT).mock(
        return_value=httpx.Response(200, json=_completion('{"claims": ["claim-1"]}'))
    )

    response = _gateway().complete_checked(_request(CLAIMS_SCHEMA), allowed_references={"claim-1"})

    assert response.structured == {"claims": ["claim-1"]}


def test_fake_gateway_returns_queued_responses_and_records_calls() -> None:
    expected = TaskResponse(
        text="ok",
        structured=None,
        usage=Usage(input_tokens=1, output_tokens=2, cost_usd=0.0),
        model_revision="fixture",
    )
    fake = FakeGateway([expected])
    request = _request()

    assert fake.complete(request) == expected
    assert fake.calls == [request]
    with pytest.raises(LookupError):
        fake.complete(request)


@pytest.mark.skipif(
    not os.environ.get("SL_MODEL_API_KEY"), reason="SL_MODEL_API_KEY is not set"
)
def test_live_completion_when_a_key_is_supplied() -> None:
    registration = ModelRegistration(
        provider="openai-compatible",
        model_id=os.environ.get("SL_MODEL_ID", "gpt-4o-mini"),
        revision="live",
        advertised_context=128_000,
        usable_input=120_000,
        max_output=64,
        tokenizer=RegisteredTokenizer(name="char-ratio", kind="heuristic"),
        release_date=None,
        training_cutoff=None,
        price_version="2026-12-01",
        approved=True,
    )
    gateway = OpenAICompatibleGateway(
        registration, base_url=os.environ.get("SL_MODEL_BASE_URL", "https://api.openai.com/v1")
    )

    response = gateway.complete(
        TaskRequest(
            task="reviewer",
            model_policy="live",
            prompt="Reply with the single word ok.",
            max_output_tokens=8,
        )
    )

    assert response.text
    assert response.usage.input_tokens > 0
