"""Share schema validation and provider error translation across agents."""

from functools import cache

from google import genai
from google.genai import errors, types
from httpx import RequestError
from pydantic import BaseModel, ValidationError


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
            raise GeminiError("Gemini returned an empty response.")
        return response_type.model_validate_json(response_text)
    except (errors.APIError, RequestError, ValidationError) as exc:
        raise GeminiError("Gemini did not return usable structured output.") from exc
