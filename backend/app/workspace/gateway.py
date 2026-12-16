"""Provider-neutral model gateway over OpenAI-compatible HTTP (spec 9.2, R19).

Live calls require an approved ``ModelRegistration`` and ``SL_MODEL_API_KEY``.
Usage is mapped from the provider response and priced with a versioned table;
structured output is validated against the request's response schema and any
returned IDs are resolved against the actual input with
``verify_references``.
"""

from __future__ import annotations

import json
import os
import re
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

import httpx

from app.workspace.base import (
    ModelRegistration,
    TaskRequest,
    TaskResponse,
    Usage,
    verify_references,
)
from app.workspace.tokens import counter_for

API_KEY_ENV = "SL_MODEL_API_KEY"
DEFAULT_BASE_URL = "https://api.openai.com/v1"
RETRYABLE_STATUS = frozenset({429, 500, 502, 503, 504})
AUTH_STATUS = frozenset({401, 403})
DEFAULT_REFERENCE_FIELDS = ("claims", "objections", "evidence_ids", "nearest_work_ids")


class GatewayError(Exception):
    """Base class for model gateway failures."""


class MissingAPIKey(GatewayError):
    """No ``SL_MODEL_API_KEY`` is configured: live model calls are disabled."""


class UnapprovedModel(GatewayError):
    """The model registration has not been approved for use."""


class UnknownModelPrice(GatewayError):
    """No price table entry exists for this model at this price version."""


class ModelLimitExceeded(GatewayError):
    """A request or its usage exceeds the registration's declared limits."""


class SchemaViolation(GatewayError):
    """Structured model output does not satisfy the requested schema."""


class GatewayHTTPError(GatewayError):
    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code


class GatewayAuthError(GatewayHTTPError):
    """401/403: never retried."""


class GatewayRateLimitError(GatewayHTTPError):
    """429 after retries are exhausted."""


@dataclass(frozen=True)
class ModelPrice:
    input_per_million: float
    output_per_million: float


PriceTable = Mapping[tuple[str, str], ModelPrice]

PRICE_TABLE: PriceTable = {}
"""Prices are registered per (model ID, price version); an unregistered pair fails closed.

The repository ships no real prices: a deployment registers its approved schedule
and passes it to :class:`OpenAICompatibleGateway`, or installs it here.
"""


def price_for(
    model_id: str,
    price_version: str,
    input_tokens: int,
    output_tokens: int,
    prices: PriceTable = PRICE_TABLE,
) -> float:
    price = prices.get((model_id, price_version))
    if price is None:
        known = ", ".join(f"{model}@{version}" for model, version in sorted(prices))
        raise UnknownModelPrice(
            f"no price registered for model {model_id!r} at price version "
            f"{price_version!r}; known: {known or 'none'}"
        )
    return (
        input_tokens * price.input_per_million + output_tokens * price.output_per_million
    ) / 1_000_000


def _json_name(value: object) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, (int, float)):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    if isinstance(value, dict):
        return "object"
    return type(value).__name__


def _type_matches(value: object, expected: str) -> bool:
    match expected:
        case "object":
            return isinstance(value, dict)
        case "array":
            return isinstance(value, list)
        case "string":
            return isinstance(value, str)
        case "number":
            return isinstance(value, (int, float)) and not isinstance(value, bool)
        case "integer":
            return isinstance(value, int) and not isinstance(value, bool)
        case "boolean":
            return isinstance(value, bool)
        case "null":
            return value is None
        case _:
            raise SchemaViolation(f"unsupported schema type {expected!r}")


def _string_list(value: object) -> list[str] | None:
    if isinstance(value, list) and all(isinstance(entry, str) for entry in value):
        return [str(entry) for entry in value]
    return None


def validate_structured(value: object, schema: Mapping[str, object], path: str = "$") -> None:
    """jsonschema-style validation for the subset of keywords we emit."""
    expected = schema.get("type")
    if expected is not None:
        names = _string_list(expected)
        if names is None:
            if not isinstance(expected, str):
                raise SchemaViolation(f"{path}: schema 'type' must be a string or list")
            names = [expected]
        if not any(_type_matches(value, name) for name in names):
            raise SchemaViolation(
                f"{path}: expected {' or '.join(names)}, got {_json_name(value)}"
            )

    enum_values = schema.get("enum")
    if isinstance(enum_values, list) and value not in enum_values:
        raise SchemaViolation(f"{path}: {value!r} is not one of {enum_values!r}")

    if isinstance(value, dict):
        properties = schema.get("properties")
        required = _string_list(schema.get("required")) or []
        for name in required:
            if name not in value:
                raise SchemaViolation(f"{path}: missing required property {name!r}")
        if isinstance(properties, dict):
            for name, subschema in properties.items():
                if name in value and isinstance(subschema, dict):
                    validate_structured(value[name], subschema, f"{path}.{name}")
        if schema.get("additionalProperties") is False and isinstance(properties, dict):
            extras = sorted(str(key) for key in value if key not in properties)
            if extras:
                raise SchemaViolation(f"{path}: unexpected properties {extras}")

    if isinstance(value, list):
        min_items = schema.get("minItems")
        max_items = schema.get("maxItems")
        if isinstance(min_items, int) and len(value) < min_items:
            raise SchemaViolation(f"{path}: fewer than {min_items} items")
        if isinstance(max_items, int) and len(value) > max_items:
            raise SchemaViolation(f"{path}: more than {max_items} items")
        items = schema.get("items")
        if isinstance(items, dict):
            for index, element in enumerate(value):
                validate_structured(element, items, f"{path}[{index}]")

    if isinstance(value, str):
        min_length = schema.get("minLength")
        max_length = schema.get("maxLength")
        if isinstance(min_length, int) and len(value) < min_length:
            raise SchemaViolation(f"{path}: shorter than {min_length} characters")
        if isinstance(max_length, int) and len(value) > max_length:
            raise SchemaViolation(f"{path}: longer than {max_length} characters")
        pattern = schema.get("pattern")
        if isinstance(pattern, str) and re.search(pattern, value) is None:
            raise SchemaViolation(f"{path}: does not match pattern {pattern!r}")

    if isinstance(value, (int, float)) and not isinstance(value, bool):
        minimum = schema.get("minimum")
        maximum = schema.get("maximum")
        if isinstance(minimum, (int, float)) and value < minimum:
            raise SchemaViolation(f"{path}: below minimum {minimum}")
        if isinstance(maximum, (int, float)) and value > maximum:
            raise SchemaViolation(f"{path}: above maximum {maximum}")


def parse_structured(text: str, schema: Mapping[str, object]) -> dict[str, object]:
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as exc:
        raise SchemaViolation(f"model output is not valid JSON: {exc}") from exc
    if not isinstance(parsed, dict):
        raise SchemaViolation(f"model output is {_json_name(parsed)}, not a JSON object")
    validate_structured(parsed, schema)
    return parsed


def verify_structured_references(
    structured: Mapping[str, object],
    allowed: Iterable[str],
    reference_fields: Sequence[str] = DEFAULT_REFERENCE_FIELDS,
) -> None:
    """Resolve every returned ID field against the actual input."""
    references: list[str] = []
    for field_name in reference_fields:
        value = structured.get(field_name)
        if value is None:
            continue
        if isinstance(value, str):
            references.append(value)
        elif isinstance(value, Iterable) and not isinstance(value, (bytes, Mapping)):
            for entry in value:
                if not isinstance(entry, str):
                    raise SchemaViolation(
                        f"reference field {field_name!r} contains a non-string ID"
                    )
                references.append(entry)
        else:
            raise SchemaViolation(
                f"reference field {field_name!r} is not an ID or a list of IDs"
            )
    verify_references(references, allowed)


def _repair_prompt(prompt: str, invalid: str, error: SchemaViolation) -> str:
    return (
        f"{prompt}\n\n"
        f"Your previous reply was rejected by schema validation: {error}\n"
        f"Previous reply:\n{invalid}\n"
        "Reply again with only valid JSON matching the requested schema."
    )


def _add_usage(first: Usage, second: Usage) -> Usage:
    return Usage(
        input_tokens=first.input_tokens + second.input_tokens,
        output_tokens=first.output_tokens + second.output_tokens,
        cost_usd=first.cost_usd + second.cost_usd,
    )


class OpenAICompatibleGateway:
    """OpenAI-compatible chat-completions adapter with usage accounting."""

    def __init__(
        self,
        registration: ModelRegistration,
        *,
        base_url: str = DEFAULT_BASE_URL,
        api_key: str | None = None,
        max_retries: int = 2,
        base_delay_seconds: float = 0.5,
        timeout_seconds: float = 60.0,
        sleep: Callable[[float], None] = time.sleep,
        client: httpx.Client | None = None,
        prices: PriceTable | None = None,
    ) -> None:
        self.registration = registration
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.max_retries = max_retries
        self.base_delay_seconds = base_delay_seconds
        self.timeout_seconds = timeout_seconds
        self.sleep = sleep
        self.client = client
        self.prices = PRICE_TABLE if prices is None else prices

    @property
    def endpoint(self) -> str:
        return f"{self.base_url}/chat/completions"

    def complete(self, request: TaskRequest) -> TaskResponse:
        api_key = self._checked_api_key()
        payload = self._payload(request)
        self._check_request_limits(request, payload)
        data = self._post(payload, api_key)
        text, usage = self._read_completion(data)
        structured = None
        if request.response_schema is not None:
            text, usage, structured = self._structured_completion(
                request, text, usage, api_key
            )
        self._check_reported_usage(usage)
        return TaskResponse(
            text=text,
            structured=structured,
            usage=usage,
            model_revision=self.registration.revision,
        )

    def _structured_completion(
        self,
        request: TaskRequest,
        text: str,
        usage: Usage,
        api_key: str,
    ) -> tuple[str, Usage, dict[str, object]]:
        """Parse, allowing the single repair attempt spec section 9 permits."""
        assert request.response_schema is not None
        try:
            return text, usage, parse_structured(text, request.response_schema)
        except SchemaViolation as error:
            repair = replace(request, prompt=_repair_prompt(request.prompt, text, error))
            payload = self._payload(repair)
            self._check_request_limits(repair, payload)
            data = self._post(payload, api_key)
            repaired_text, repaired_usage = self._read_completion(data)
            structured = parse_structured(repaired_text, request.response_schema)
            return repaired_text, _add_usage(usage, repaired_usage), structured

    def complete_checked(
        self,
        request: TaskRequest,
        allowed_references: Iterable[str],
        reference_fields: Sequence[str] = DEFAULT_REFERENCE_FIELDS,
    ) -> TaskResponse:
        response = self.complete(request)
        if response.structured is None:
            raise SchemaViolation("reference verification requires a response schema")
        verify_structured_references(response.structured, allowed_references, reference_fields)
        return response

    def _checked_api_key(self) -> str:
        if not self.registration.approved:
            raise UnapprovedModel(
                f"model {self.registration.model_id}@{self.registration.revision} "
                "is not approved for use"
            )
        api_key = self.api_key or os.environ.get(API_KEY_ENV)
        if not api_key:
            raise MissingAPIKey(f"{API_KEY_ENV} is not set; live model calls are disabled")
        return api_key

    def _check_request_limits(
        self, request: TaskRequest, payload: Mapping[str, Any]
    ) -> None:
        """Enforce the registered provider limits before spending a call."""
        if request.max_output_tokens > self.registration.max_output:
            raise ModelLimitExceeded(
                f"requested output budget {request.max_output_tokens} exceeds the "
                f"registered maximum output {self.registration.max_output} for "
                f"{self.registration.model_id}"
            )
        counter = counter_for(self.registration.tokenizer)
        estimated = counter.count(json.dumps(payload, sort_keys=True))
        if estimated > self.registration.usable_input:
            raise ModelLimitExceeded(
                f"request needs about {estimated} input tokens, above the registered "
                f"usable input {self.registration.usable_input} for "
                f"{self.registration.model_id}"
            )

    def _check_reported_usage(self, usage: Usage) -> None:
        """Enforce the registered provider limits on the provider's own token counts."""
        if usage.input_tokens > self.registration.usable_input:
            raise ModelLimitExceeded(
                f"provider reported {usage.input_tokens} input tokens, above the "
                f"registered usable input {self.registration.usable_input} for "
                f"{self.registration.model_id}"
            )
        if usage.output_tokens > self.registration.max_output:
            raise ModelLimitExceeded(
                f"provider reported {usage.output_tokens} output tokens, above the "
                f"registered maximum output {self.registration.max_output} for "
                f"{self.registration.model_id}"
            )

    def _payload(self, request: TaskRequest) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": self.registration.model_id,
            "messages": [
                {"role": "system", "content": f"task: {request.task}"},
                {"role": "user", "content": request.prompt},
            ],
            "max_tokens": request.max_output_tokens,
            "temperature": request.temperature,
        }
        if request.response_schema is not None:
            payload["response_format"] = {"type": "json_object"}
        return payload

    def _post(self, payload: Mapping[str, Any], api_key: str) -> Mapping[str, Any]:
        headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
        if self.client is not None:
            return self._post_with(self.client, payload, headers)
        with httpx.Client(timeout=self.timeout_seconds) as client:
            return self._post_with(client, payload, headers)

    def _post_with(
        self, client: httpx.Client, payload: Mapping[str, Any], headers: Mapping[str, str]
    ) -> Mapping[str, Any]:
        attempts = 0
        while True:
            try:
                response = client.post(self.endpoint, json=payload, headers=headers)
            except httpx.TransportError as exc:
                attempts += 1
                if attempts > self.max_retries:
                    raise GatewayError(f"model request failed: {exc}") from exc
                self.sleep(self.base_delay_seconds * 2 ** (attempts - 1))
                continue
            if response.status_code in RETRYABLE_STATUS:
                attempts += 1
                if attempts > self.max_retries:
                    raise self._http_error(response)
                self.sleep(self.base_delay_seconds * 2 ** (attempts - 1))
                continue
            if response.status_code >= 400:
                raise self._http_error(response)
            try:
                data = response.json()
            except ValueError as exc:
                raise GatewayError("model endpoint returned a non-JSON body") from exc
            if not isinstance(data, dict):
                raise GatewayError("model endpoint returned a non-object JSON body")
            return data

    @staticmethod
    def _http_error(response: httpx.Response) -> GatewayHTTPError:
        message = f"model endpoint returned HTTP {response.status_code}"
        if response.status_code in AUTH_STATUS:
            return GatewayAuthError(response.status_code, message)
        if response.status_code == 429:
            return GatewayRateLimitError(response.status_code, message)
        return GatewayHTTPError(response.status_code, message)

    def _read_completion(self, data: Mapping[str, Any]) -> tuple[str, Usage]:
        try:
            content = data["choices"][0]["message"]["content"]
            input_tokens = data["usage"]["prompt_tokens"]
            output_tokens = data["usage"]["completion_tokens"]
        except (KeyError, IndexError, TypeError) as exc:
            raise GatewayError("malformed chat-completions response") from exc
        if (
            not isinstance(content, str)
            or not isinstance(input_tokens, int)
            or not isinstance(output_tokens, int)
        ):
            raise GatewayError("malformed chat-completions response")
        return content, Usage(
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cost_usd=price_for(
                self.registration.model_id,
                self.registration.price_version,
                input_tokens,
                output_tokens,
                self.prices,
            ),
        )


class FakeGateway:
    """Deterministic in-memory gateway: queued responses, recorded calls."""

    def __init__(self, responses: Sequence[TaskResponse] = ()) -> None:
        self._responses = list(responses)
        self.calls: list[TaskRequest] = []

    def complete(self, request: TaskRequest) -> TaskResponse:
        self.calls.append(request)
        if not self._responses:
            raise LookupError("FakeGateway has no response queued")
        return self._responses.pop(0)
