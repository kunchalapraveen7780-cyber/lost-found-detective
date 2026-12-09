"""Check browser pages and their private report list through FastAPI."""

import re
from collections.abc import Callable
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.config import Settings
from app.main import create_app
from app.routes.web import PAGES


@pytest.mark.parametrize("path", list(PAGES))
def test_page_landmarks(client: TestClient, path: str) -> None:
    """Render each page with landmarks, one main heading, and labeled inputs."""
    response = client.get(path)
    assert response.status_code == 200
    html = response.text
    for tag in ("header", "nav", "main", "footer"):
        assert f"<{tag}" in html
    assert html.count("<h1>") == 1
    assert 'href="#content"' in html
    assert "Built by Kunchala Praveen Kumar" in html
    assert 'data-maps-key=""' in html
    for field_id in re.findall(r'<(?:input|textarea|select) [^>]*\bid="([^"]+)"', html):
        assert f'<label for="{field_id}">' in html
    for described in re.findall(r'aria-describedby="([^"]+)"', html):
        for hint_id in described.split():
            assert f'id="{hint_id}"' in html
    assert "frame-ancestors 'none'" in response.headers["Content-Security-Policy"]


def test_map_setting_escaped(settings: Settings, gemini_call: MagicMock) -> None:
    """Render the optional browser setting safely and omit it on unrelated pages."""
    setting = 'test"><script>alert(1)</script>'
    app = create_app(settings.model_copy(update={"maps_browser_key": SecretStr(setting)}))
    with TestClient(app) as client:
        html = client.get("/report/lost").text
        assert "<script>alert(1)</script>" not in html
        assert "test&#34;&gt;&lt;script&gt;" in html
        assert 'data-maps-key=""' in client.get("/agent-activity").text


def test_my_reports_only_returns_own_records(
    client: TestClient, image_bytes: Callable[[str], bytes],
) -> None:
    """List the actor's reports without any descriptions, images, or clues."""
    image = ("wallet.png", image_bytes("PNG"), "image/png")
    form = {"description": "Private details", "location": "Library", "occurred_at": "2026-12-01T10:00:00Z"}
    submission = client.post("/lost", data=form, files={"image": image})
    assert submission.status_code == 201
    assert client.get("/my/reports").status_code == 401
    other = client.post("/identity").json()["token"]
    assert client.get("/my/reports", headers={"Authorization": f"Bearer {other}"}).json() == []
    token = submission.json()["identity"]["token"]
    reports = client.get("/my/reports", headers={"Authorization": f"Bearer {token}"})
    (report,) = reports.json()
    assert report["id"] == submission.json()["id"]
    assert set(report) == {"id", "kind", "location", "occurred_at"}


@pytest.mark.parametrize("path", ["/health", "/demo", "/my/reports", "/missing-page"])
def test_security_headers(client: TestClient, path: str) -> None:
    """Protect API, HTML and error responses against framing and MIME sniffing."""
    response = client.get(path, headers={"Origin": "https://external.example"})
    assert response.headers["X-Frame-Options"] == "DENY"
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert "frame-ancestors 'none'" in response.headers["Content-Security-Policy"]
    assert "Referrer-Policy" in response.headers
    assert "Access-Control-Allow-Origin" not in response.headers


def test_frontend_never_parses_strings_as_html() -> None:
    """Keep user data on the textContent path so stored payloads render as text."""
    from app.routes.web import WEB_ROOT

    for script in (WEB_ROOT / "static").glob("*.js"):
        source = script.read_text(encoding="utf-8")
        for sink in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval("):
            assert sink not in source, f"{script.name} uses {sink}"
