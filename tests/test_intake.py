"""Unit tests for the Gemini handoff and response validation."""

from io import BytesIO
from unittest.mock import MagicMock

import pytest
from google import genai
from google.genai import types
from httpx import ReadTimeout
from PIL import Image

from app.agents.intake import IntakeAgent, IntakeError, fallback_analysis
from app.config import Settings
from app.db import SQLiteItemRepository


def test_agent_sends_image_description_and_schema(gemini_call: MagicMock) -> None:
    """Send both evidence sources once and retain the private Gemini fields."""
    with genai.Client(api_key="test-key", vertexai=False) as client:
        result = IntakeAgent(client, "test-model").analyze(b"image", "image/png", "Blue wallet")

    gemini_call.assert_called_once()
    call = gemini_call.call_args.kwargs
    assert call["model"] == "test-model"
    image, description = call["contents"]
    assert image.inline_data.data == b"image"
    assert image.inline_data.mime_type == "image/png"
    assert description.text == "Blue wallet"
    assert call["config"].response_mime_type == "application/json"
    assert "hidden_details" in call["config"].response_json_schema["required"]
    assert result.hidden_details == ["star drawn inside coin pouch"]


@pytest.mark.parametrize("text", ["", "not JSON", '{"category":"wallet"}'])
def test_agent_rejects_invalid_structured_output(gemini_call: MagicMock, text: str) -> None:
    """Reject empty replies, malformed JSON, and incomplete attributes."""
    gemini_call.return_value = types.GenerateContentResponse(
        candidates=[types.Candidate(content=types.Content(parts=[types.Part(text=text)]))]
    )
    with genai.Client(api_key="test-key", vertexai=False) as client, pytest.raises(IntakeError):
        IntakeAgent(client, "test-model").analyze(b"image", "image/png", "Blue wallet")


def test_agent_handles_timeout(gemini_call: MagicMock) -> None:
    """Translate a network timeout to the agent's error type."""
    gemini_call.side_effect = ReadTimeout("timed out")
    with genai.Client(api_key="test-key", vertexai=False) as client, pytest.raises(IntakeError):
        IntakeAgent(client, "test-model").analyze(b"image", "image/png", "Blue wallet")


def test_repeated_intake_uses_persisted_result(gemini_call: MagicMock, settings: Settings) -> None:
    """Reuse identical evidence across new agent instances."""
    repository = SQLiteItemRepository(settings.database_path)
    with genai.Client(api_key="test-key", vertexai=False) as client:
        first = IntakeAgent(client, "test-model", repository).analyze(b"image", "image/png", "Blue wallet")
        second = IntakeAgent(client, "test-model", repository).analyze(b"image", "image/png", "Blue wallet")
    assert first == second
    gemini_call.assert_called_once()


def test_large_photo_is_resized_before_gemini(gemini_call: MagicMock) -> None:
    """Bound the model input while preserving the photograph's proportions."""
    data = BytesIO()
    Image.new("RGB", (2200, 500), "blue").save(data, format="PNG", compress_level=0)
    with genai.Client(api_key="test-key", vertexai=False) as client:
        IntakeAgent(client, "test-model").analyze(data.getvalue(), "image/png", "Wallet")
    photo = gemini_call.call_args.kwargs["contents"][0].inline_data
    assert photo.mime_type == "image/jpeg"
    with Image.open(BytesIO(photo.data)) as resized:
        assert resized.width == 1600
        assert resized.height == round(500 * 1600 / 2200)


def _api_error(code: int) -> Exception:
    from google.genai.errors import APIError

    return APIError(code, {"error": {"message": "provider internals", "code": code}})


def test_transient_failures_are_retried_then_succeed(gemini_call: MagicMock) -> None:
    """Retry timeouts, rate limits, and 5xx replies with backoff before succeeding."""
    response = gemini_call.return_value
    gemini_call.side_effect = [ReadTimeout("timed out"), _api_error(429), response]
    pauses: list[float] = []
    with genai.Client(api_key="test-key", vertexai=False) as client:
        agent = IntakeAgent(client, "test-model", retry_delays=(0.1, 0.2), pause=pauses.append)
        result = agent.analyze(b"image", "image/png", "Blue wallet")
    assert result.category == "wallet"
    assert gemini_call.call_count == 3
    assert pauses == [0.1, 0.2]


def test_transient_failures_stop_after_two_retries(gemini_call: MagicMock) -> None:
    """Give up after the initial attempt plus two retries."""
    gemini_call.side_effect = _api_error(503)
    pauses: list[float] = []
    with genai.Client(api_key="test-key", vertexai=False) as client, pytest.raises(IntakeError) as info:
        IntakeAgent(client, "test-model", pause=pauses.append).analyze(b"image", "image/png", "Blue wallet")
    assert info.value.transient
    assert gemini_call.call_count == 3
    assert pauses == [0.5, 1.5]


@pytest.mark.parametrize("code", [400, 403])
def test_permanent_failures_are_not_retried(gemini_call: MagicMock, code: int) -> None:
    """Do not waste time retrying a rejected key or malformed request."""
    gemini_call.side_effect = _api_error(code)
    pauses: list[float] = []
    with genai.Client(api_key="test-key", vertexai=False) as client, pytest.raises(IntakeError):
        IntakeAgent(client, "test-model", pause=pauses.append).analyze(b"image", "image/png", "Blue wallet")
    gemini_call.assert_called_once()
    assert pauses == []


@pytest.mark.parametrize(
    ("description", "category", "color"),
    [
        ("Black leather wallet with two cards", "wallet", "black"),
        ("Lost my blue school bag near the canteen", "backpack", "blue"),
        ("Red case on a silver iPhone 15", "phone", "red"),
        ("Bunch of keys on a keyring", "keys", None),
        ("Green water bottle with stickers", "water bottle", "green"),
        ("Something small, not sure what it is", "unknown", None),
    ],
)
def test_fallback_infers_category_from_text(description: str, category: str, color: str | None) -> None:
    """Derive conservative public details from the description alone."""
    result = fallback_analysis(description)
    assert result.category == category
    assert result.color == color
    assert result.hidden_details == []
    assert result.sensitive_regions is None
