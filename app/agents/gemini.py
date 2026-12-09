"""Share schema validation and provider error translation across agents."""

from collections.abc import Callable
from functools import cache
from logging import getLogger
from time import sleep

from google import genai
from google.genai import errors, types
from httpx import RequestError
from pydantic import BaseModel, ValidationError

logger = getLogger(__name__)
RETRY_DELAYS = (0.5, 1.5)


def _provider_reason(error: errors.APIError) -> str:
    """Classify provider failures without logging the response body."""
    payload = error.details.get("error", {})
    reasons = {entry.get("reason") for entry in payload.get("details", []) if isinstance(entry, dict)}
    for reason in ("API_KEY_INVALID", "API_KEY_SERVICE_BLOCKED", "SERVICE_DISABLED", "BILLING_DISABLED"):
        if reason in reasons:
            return reason
    message = (error.message or "").lower()
    if "schema" in message:
        return "SCHEMA_REJECTED"
    if "api key" in message:
        return "KEY_REJECTED"
    if "billing" in message or "location is not supported" in message:
        return "BILLING_OR_REGION"
    if error.status in ("INVALID_ARGUMENT", "FAILED_PRECONDITION", "PERMISSION_DENIED", "NOT_FOUND"):
        return error.status
    return "UNCLASSIFIED"


class GeminiError(Exception):
    """The provider did not return usable structured output."""

    def __init__(self, message: str, *, reason: str | None = None, transient: bool = False) -> None:
        super().__init__(message)
        self.reason = reason
        self.transient = transient


def _is_transient(error: Exception) -> bool:
    """Treat network failures, rate limits, and provider 5xx replies as retryable."""
    if isinstance(error, RequestError):
        return True
    if isinstance(error, errors.APIError):
        return error.code == 429 or (isinstance(error.code, int) and error.code >= 500)
    return False


@cache
def _schema(response_type: type[BaseModel]) -> dict:
    """Send a simple JSON schema while Pydantic enforces the full model."""
    schema = response_type.model_json_schema()
    definitions = schema.get("$defs", {})

    def simplify(node: dict) -> dict:
        if "$ref" in node:
            return simplify(definitions[node["$ref"].rsplit("/", 1)[-1]])
        result = {key: node[key] for key in ("type", "enum", "required") if key in node}
        if "const" in node:
            result["enum"] = [node["const"]]
        if "properties" in node:
            result["properties"] = {
                name: simplify(value) for name, value in node["properties"].items()
            }
        if "items" in node:
            result["items"] = simplify(node["items"])
        if "anyOf" in node:
            result["anyOf"] = [simplify(choice) for choice in node["anyOf"]]
        return result

    return simplify(schema)


def generate_json[T: BaseModel](
    client: genai.Client,
    model: str,
    response_type: type[T],
    contents: list[types.Part],
    instruction: str,
) -> T:
    """Call Gemini once and validate its structured JSON."""
    try:
        response = client.models.generate_content(
            model=model,
            contents=contents,
            config=types.GenerateContentConfig(
                system_instruction=instruction,
                response_mime_type="application/json",
                response_json_schema=_schema(response_type),
            ),
        )
        response_text = response.text
        if not response_text:
            logger.warning("Gemini returned empty output for %s", response_type.__name__)
            raise GeminiError("Gemini returned an empty response.")
        return response_type.model_validate_json(response_text)
    except (errors.APIError, RequestError, ValidationError) as exc:
        reason = _provider_reason(exc) if isinstance(exc, errors.APIError) else "LOCAL"
        logger.warning(
            "Gemini request failed for %s: error=%s status=%s reason=%s",
            response_type.__name__,
            type(exc).__name__,
            exc.code if isinstance(exc, errors.APIError) else None,
            reason,
        )
        raise GeminiError(
            "Gemini did not return usable structured output.", reason=reason, transient=_is_transient(exc)
        ) from exc


def with_retries[T](
    call: Callable[[], T], delays: tuple[float, ...] = RETRY_DELAYS, pause: Callable[[float], None] = sleep,
) -> T:
    """Retry timeouts, rate limits, and provider 5xx replies with a short backoff."""
    for attempt, delay in enumerate((*delays, None), start=1):
        try:
            return call()
        except GeminiError as exc:
            if not exc.transient or delay is None:
                raise
            logger.info("Retrying transient Gemini failure (attempt %d)", attempt)
            pause(delay)
    raise AssertionError("unreachable")  # pragma: no cover
