"""Integration tests for multipart intake, validation, and persistence."""

import sqlite3
from collections.abc import Callable
from contextlib import closing
from datetime import datetime
from unittest.mock import MagicMock
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from google.genai.errors import ServerError

from app.config import Settings
from app.db import SQLiteItemRepository
from app.main import create_app
from app.routes.submissions import MAX_IMAGE_BYTES

FORM = {
    "description": "Blue wallet",
    "location": "Central Library'); DROP TABLE submissions; --",
    "occurred_at": "2026-12-01T10:15:00+05:30",
}


@pytest.mark.parametrize(
    ("kind", "filename", "mime_type", "format_name"),
    [("lost", "wallet.jpg", "image/jpeg", "JPEG"), ("found", "wallet.png", "image/png", "PNG")],
)
def test_submission_round_trip(
    client: TestClient,
    settings: Settings,
    gemini_call: MagicMock,
    image_bytes: Callable[[str], bytes],
    kind: str,
    filename: str,
    mime_type: str,
    format_name: str,
) -> None:
    """Return a public receipt and preserve the full record and its image in SQLite."""
    upload = image_bytes(format_name)
    response = client.post(f"/{kind}", data=FORM, files={"image": (filename, upload, mime_type)})
    assert response.status_code == 201, response.text
    receipt = response.json()
    assert receipt["kind"] == kind
    assert receipt["details"] == {
        "category": "wallet",
        "color": "blue",
        "brand": None,
        "unique_marks": ["scuffed corner"],
    }
    repository = SQLiteItemRepository(settings.database_path)
    saved = repository.get(UUID(receipt["id"]))
    assert saved is not None
    record, image = saved
    assert record.kind == kind
    assert record.description == FORM["description"]
    assert record.location == FORM["location"]
    assert record.occurred_at == datetime.fromisoformat(FORM["occurred_at"])
    assert record.image_type == mime_type
    assert record.details.hidden_details == ["star drawn inside coin pouch"]
    assert image == upload
    gemini_call.assert_called_once()


@pytest.mark.parametrize(
    ("filename", "mime_type", "format_name"),
    [
        ("wallet.gif", "image/gif", "GIF"),
        ("wallet.png", "image/jpeg", "PNG"),
        ("wallet.png", "image/png", "JPEG"),
        ("wallet.png", "image/png", ""),
    ],
)
def test_disallowed_or_corrupt_upload(
    client: TestClient,
    gemini_call: MagicMock,
    image_bytes: Callable[[str], bytes],
    filename: str,
    mime_type: str,
    format_name: str,
) -> None:
    """Reject unsupported formats and false image declarations before calling Gemini."""
    upload = image_bytes(format_name) if format_name else b"invalid image"
    response = client.post("/found", data=FORM, files={"image": (filename, upload, mime_type)})
    assert response.status_code == 415
    gemini_call.assert_not_called()


@pytest.mark.parametrize("size", [MAX_IMAGE_BYTES + 1, MAX_IMAGE_BYTES + 128 * 1024])
def test_upload_size_limit(client: TestClient, gemini_call: MagicMock, size: int) -> None:
    """Reject oversized images both within and beyond the multipart body limit."""
    files = {"image": ("wallet.png", b"0" * size, "image/png")}
    response = client.post("/lost", data=FORM, files=files)
    assert response.status_code == 413
    assert response.headers["content-type"].startswith("application/json")
    assert response.json() == {"detail": "Photo must be 5 MB or smaller."}
    gemini_call.assert_not_called()


def test_oversized_body_without_length_gets_json_413(client: TestClient, gemini_call: MagicMock) -> None:
    """Return JSON even when the body limit trips while streaming a chunked upload."""
    def chunks():
        for _ in range(8):
            yield b"0" * (1024 * 1024)

    response = client.post(
        "/lost", content=chunks(), headers={"Content-Type": "multipart/form-data; boundary=x"}
    )
    assert response.status_code == 413
    assert response.json() == {"detail": "Photo must be 5 MB or smaller."}
    gemini_call.assert_not_called()


def test_declared_oversized_body_is_rejected_before_reading(
    client: TestClient, gemini_call: MagicMock
) -> None:
    """Answer an oversized Content-Length immediately with JSON."""
    response = client.post(
        "/lost", content=b"0" * (7 * 1024 * 1024),
        headers={"Content-Type": "multipart/form-data; boundary=x"},
    )
    assert response.status_code == 413
    assert response.json() == {"detail": "Photo must be 5 MB or smaller."}
    gemini_call.assert_not_called()


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("description", "   "),
        ("description", "a" * 2001),
        ("location", ""),
        ("occurred_at", "2026-12-01T10:15:00"),
    ],
)
def test_invalid_form_field(
    client: TestClient,
    gemini_call: MagicMock,
    image_bytes: Callable[[str], bytes],
    field: str,
    value: str,
) -> None:
    """Return a field-specific error before calling Gemini."""
    response = client.post(
        "/lost",
        data={**FORM, field: value},
        files={"image": ("wallet.png", image_bytes("PNG"), "image/png")},
    )
    assert response.status_code == 422
    errors = response.json()["detail"]
    assert errors[0]["loc"] == ["body", field]
    assert "input" not in errors[0]
    gemini_call.assert_not_called()


def test_provider_failure_saves_description_only_report(
    client: TestClient,
    settings: Settings,
    gemini_call: MagicMock,
    image_bytes: Callable[[str], bytes],
) -> None:
    """Keep the report with text-derived details and log a sanitized degraded step."""
    gemini_call.side_effect = ServerError(503, {"error": {"message": "provider internals"}})
    response = client.post(
        "/found", data=FORM, files={"image": ("wallet.png", image_bytes("PNG"), "image/png")}
    )
    assert response.status_code == 201
    body = response.json()
    assert body["analysis"] == "description-only"
    assert body["details"]["category"] == "wallet"
    assert "provider internals" not in response.text
    assert gemini_call.call_count == 3
    with closing(sqlite3.connect(settings.database_path)) as connection:
        assert connection.execute("SELECT COUNT(*) FROM submissions").fetchone() == (1,)
    log = client.get(f"/activity/{body['id']}")
    assert "Intake degraded" in log.text
    assert "provider internals" not in log.text


def test_missing_key(
    settings: Settings, gemini_call: MagicMock, image_bytes: Callable[[str], bytes]
) -> None:
    """Keep the API available for documentation and report disabled intake clearly."""
    with TestClient(create_app(settings.model_copy(update={"gemini_api_key": None}))) as client:
        assert client.get("/openapi.json").status_code == 200
        response = client.post(
            "/lost", data=FORM, files={"image": ("wallet.png", image_bytes("PNG"), "image/png")}
        )
    assert response.status_code == 503
    gemini_call.assert_not_called()


def test_rate_limited_upload_and_generic_server_error(
    settings: Settings, gemini_call: MagicMock, image_bytes: Callable[[str], bytes],
) -> None:
    """Limit uploads and keep an unexpected provider exception out of the response."""
    limited = settings.model_copy(update={"submission_rate_limit": 1})
    gemini_call.side_effect = RuntimeError("private upstream evidence")
    with TestClient(create_app(limited), raise_server_exceptions=False) as client:
        files = {"image": ("wallet.png", image_bytes("PNG"), "image/png")}
        failed = client.post("/lost", data=FORM, files=files)
        assert failed.status_code == 500
        assert "private upstream evidence" not in failed.text
        blocked = client.post("/lost", data=FORM, files=files)
        assert blocked.status_code == 429
        assert blocked.headers["Retry-After"] == str(settings.rate_window_seconds)
    gemini_call.assert_called_once()

@pytest.mark.parametrize("kind", ["lost", "found"])
def test_future_timestamp_is_rejected(
    client: TestClient, gemini_call: MagicMock, image_bytes: Callable[[str], bytes], kind: str,
) -> None:
    """A report can only describe an event that has already happened."""
    response = client.post(
        f"/{kind}", data={**FORM, "occurred_at": "2999-01-01T00:00:00Z"},
        files={"image": ("item.png", image_bytes("PNG"), "image/png")},
    )
    assert response.status_code == 422
    gemini_call.assert_not_called()
