"""Integration and unit coverage for sanitized workflow activity."""

from collections.abc import Callable
from uuid import uuid4

from fastapi.testclient import TestClient

from app.config import Settings
from app.db import SQLiteItemRepository
from app.orchestrator import Orchestrator


def test_submission_records_activity(client: TestClient, image_bytes: Callable[[str], bytes]) -> None:
    """Show intake and the background attempt with no submitted content."""
    response = client.post(
        "/lost",
        data={
            "description": "private description",
            "location": "private location",
            "occurred_at": "2026-12-01T10:15:00Z",
        },
        files={"image": ("wallet.png", image_bytes("PNG"), "image/png")},
    )
    assert response.status_code == 201
    item_id = response.json()["id"]
    log = client.get(f"/activity/{item_id}")
    assert [run["agent"] for run in log.json()] == ["matching", "intake"]
    assert client.get("/activity").json() == log.json()
    assert client.get(f"/activity/{uuid4()}").json() == []
    assert "private" not in log.text
    assert "coin pouch" not in log.text


def test_workflow_logs_failed_step(settings: Settings) -> None:
    """Keep the upstream exception payload out of the failure log."""
    repository = SQLiteItemRepository(settings.database_path)

    def fail(_item_id: object) -> None:
        raise RuntimeError("private exception")

    item_id = uuid4()
    Orchestrator(repository, fail).process(item_id)
    (run,) = repository.activity(10, item_id)
    assert run.status == "failed"
    assert "private exception" not in run.model_dump_json()
