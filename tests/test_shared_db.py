"""Exercise the deployed storage path with two independent app instances."""

from pathlib import Path
from secrets import token_hex
from unittest.mock import patch

import libsql
from fastapi.testclient import TestClient
from google.genai.models import Models
from pydantic import SecretStr

from app.config import Settings
from app.demo_cases import SEEDS
from app.main import create_app
from scripts.mock_gemini import generate_content


def test_shared_pickup_across_instances(tmp_path: Path) -> None:
    """Route issuance and redemption to different processes' application states."""
    settings = Settings(
        _env_file=None, database_path=tmp_path / "local.db", turso_database_url="libsql://test.invalid",
        turso_auth_token=SecretStr("test"), handover_otp_secret=SecretStr(token_hex(32)),
        gemini_api_key=SecretStr("offline-demo"),
    )
    connect = libsql.connect
    with (
        patch("app.main.libsql.connect", side_effect=lambda *a, **kw: connect(str(tmp_path / "shared.db"))),
        patch.object(Models, "generate_content", side_effect=generate_content),
        TestClient(create_app(settings)) as first,
        TestClient(create_app(settings)) as second,
    ):
        receipts = []
        for client, spec in zip((first, second), SEEDS[:2], strict=True):
            response = client.post(
                "/" + spec.kind, data=spec.form(), files={"image": ("item.png", spec.photo(), "image/png")},
            )
            response.raise_for_status()
            receipts.append(response.json())
        lost, found = receipts
        owner = {"Authorization": "Bearer " + lost["identity"]["token"]}
        finder = {"Authorization": "Bearer " + found["identity"]["token"]}
        match = second.get(f"/lost/{lost['id']}/matches", headers=owner).json()[0]
        prefix = f"/matches/{match['id']}"
        first.post(prefix + "/verify/start", headers=owner).raise_for_status()
        assert second.post(prefix + "/verify/answer", headers=owner, json={"answers": SEEDS[1].clues}).json()["passed"]
        pickup = first.get(prefix + "/handover", headers=owner).json()
        route = f"/handover/{pickup['id']}"
        code = second.post(route + "/code", headers=owner).json()["code"]
        first.post(route + "/confirm", headers=finder, json={"code": code}).raise_for_status()
        for client, headers in ((first, owner), (second, finder)):
            assert client.get(route, headers=headers).json()["resolved_at"]
            assert "item_returned" in {n["event"] for n in client.get("/notifications", headers=headers).json()}
    assert not settings.database_path.exists()
