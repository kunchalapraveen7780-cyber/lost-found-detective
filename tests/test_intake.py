"""Unit tests for the Gemini handoff and response validation."""

from unittest.mock import MagicMock

import pytest
from google import genai
from google.genai import types
from httpx import ReadTimeout

from app.agents.intake import IntakeAgent, IntakeError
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
