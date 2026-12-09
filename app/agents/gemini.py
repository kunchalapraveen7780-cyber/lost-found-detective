"""Share schema validation and provider error translation across agents."""

from functools import cache
from logging import getLogger

from google import genai
from google.genai import errors, types
from httpx import RequestError
from pydantic import BaseModel, ValidationError

logger = getLogger(__name__)

class GeminiError(Exception):
    """The provider did not return usable structured output."""


@cache
def _schema(response_type: type[BaseModel]) -> dict:
    """Build each response schema once."""
    return response_type.model_json_schema()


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
        logger.warning(
            "Gemini request failed for %s: error=%s status=%s",
            response_type.__name__,
            type(exc).__name__,
            exc.code if isinstance(exc, errors.APIError) else None,
        )
        raise GeminiError("Gemini did not return usable structured output.") from exc
