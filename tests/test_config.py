"""Tests for loading local configuration without exposing secrets."""

from pathlib import Path

import pytest

from app.config import Settings


def test_settings_load_dotenv(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Read local settings and redact the credential in representations."""
    for name in ("GEMINI_API_KEY", "GEMINI_MODEL", "DATABASE_PATH"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(tmp_path)
    Path(".env").write_text(
        "GEMINI_API_KEY=example-test-secret\nGEMINI_MODEL=test-model\nDATABASE_PATH=test.sqlite3\n",
        encoding="utf-8",
    )

    settings = Settings()

    assert settings.gemini_api_key is not None
    assert settings.gemini_api_key.get_secret_value() == "example-test-secret"
    assert "example-test-secret" not in repr(settings)
    assert settings.gemini_model == "test-model"
    assert settings.database_path == Path("test.sqlite3")
