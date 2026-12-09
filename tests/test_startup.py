"""Verify a complete offline startup and isolated, idempotent demo seeding."""

from contextlib import closing
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.demo_cases import SEEDS
from app.main import create_app
from app.startup_demo import sample_id


def test_fresh_startup_with_seed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, gemini_call: MagicMock,
) -> None:
    """Create data directories and exactly one copy of each synthetic record."""
    monkeypatch.delenv("SEED_ON_START", raising=False)
    settings = Settings(
        _env_file=None, gemini_api_key=None, uploads_path=None,
        database_path=tmp_path / "fresh" / "case.db",
    )
    app = create_app(settings)

    for _ in range(2):
        with TestClient(app) as client:
            assert client.get("/health").json() == {"status": "ok"}
            assert settings.database_path.is_file()
            for visibility in ("private", "public"):
                assert (settings.database_path.parent / "uploads" / visibility).is_dir()
            gallery = client.get("/demo")
            assert "Black leather zip wallet" in gallery.text
            assert "star inside coin pocket" not in gallery.text
            with closing(app.state.repository.connect()) as connection:
                count, largest = connection.execute("SELECT COUNT(*), MAX(length(image)) FROM submissions").fetchone()
                assert count == len(SEEDS) == 24
                assert largest < 100_000
                assert connection.execute("SELECT COUNT(*) FROM matching_index").fetchone()[0] == 0
            picture = client.get(f"/found/{sample_id('F01')}/image")
            assert picture.headers["content-type"] == "image/png"
            assert len(picture.content) < 100_000
    gemini_call.assert_not_called()


def test_seed_opt_out_and_custom_upload_path(settings: Settings, tmp_path: Path) -> None:
    """Make storage available while honoring an explicit seed opt-out."""
    uploads = tmp_path / "custom-uploads"
    app = create_app(settings.model_copy(update={"uploads_path": uploads, "gemini_api_key": None}))
    with TestClient(app) as client:
        assert client.get("/health").status_code == 200
        assert "Explore sample matches" not in client.get("/").text
        assert "sample data is disabled" in client.get("/demo").text
        assert (uploads / "private").is_dir()
        assert (uploads / "public").is_dir()
        with closing(app.state.repository.connect()) as connection:
            assert connection.execute("SELECT COUNT(*) FROM submissions").fetchone()[0] == 0
