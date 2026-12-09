"""Shared fixtures for exercising the real routes and repository offline."""

import json
from collections.abc import Callable, Iterator
from io import BytesIO
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from google.genai import models, types
from PIL import Image
from pydantic import SecretStr

from app.config import Settings
from app.main import create_app


@pytest.fixture
def image_bytes() -> Callable[[str], bytes]:
    """Create a small valid image in the requested format."""
    def make_image(format_name: str) -> bytes:
        buffer = BytesIO()
        with Image.new("RGB", (8, 8), "blue") as image:
            image.save(buffer, format=format_name)
        return buffer.getvalue()

    return make_image


@pytest.fixture
def gemini_call(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    """Replace the Gemini SDK call while preserving the SDK response type."""
    details = {
        "category": "wallet",
        "color": "blue",
        "brand": None,
        "unique_marks": ["scuffed corner"],
        "hidden_details": ["star drawn inside coin pouch"],
    }
    content = types.Content(parts=[types.Part(text=json.dumps(details))])
    response = types.GenerateContentResponse(candidates=[types.Candidate(content=content)])
    call = MagicMock(return_value=response)
    monkeypatch.setattr(models.Models, "generate_content", call)
    return call


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    """Use a temporary SQLite file and a credential reserved for tests."""
    return Settings(
        _env_file=None,
        gemini_api_key=SecretStr("test-key"),
        gemini_model="test-model",
        database_path=tmp_path / "test.sqlite3",
        seed_on_start=False,
    )


@pytest.fixture
def client(settings: Settings, gemini_call: MagicMock) -> Iterator[TestClient]:
    """Run the app lifecycle with Gemini mocked."""
    with TestClient(create_app(settings)) as test_client:
        yield test_client
