"""Exercise cached questions, private judgments, locking and rate limiting."""

import json
from datetime import UTC, datetime
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from google.genai import types

from app.models import FoundItem, IntakeResult, LostReport, Match, Position

CLUES = ["star in the coin pouch", "crooked brass clasp", "repaired with green thread"]
ANSWERS = {"answers": ["There is a star in the coin pocket.", "Bent brass clasp.", "Green stitching."]}


@pytest.fixture
def claim(client: TestClient) -> tuple[Match, dict[str, str], dict[str, str]]:
    """Save a candidate and return credentials for its two parties."""
    owner, finder = (client.post("/identity").json() for _ in range(2))
    headers = [{"Authorization": f"Bearer {person['token']}"} for person in (owner, finder)]
    state = client.app.state
    details = IntakeResult(category="wallet", color="blue", brand=None, unique_marks=[], hidden_details=CLUES)
    fields = {
        "description": "Blue wallet", "location": "Library", "occurred_at": datetime(2026, 12, 1, tzinfo=UTC),
        "position": Position(latitude=13, longitude=80), "image_type": "image/png", "details": details,
    }
    lost = LostReport(owner_id=owner["user_id"], **fields)
    found = FoundItem(owner_id=finder["user_id"], **fields)
    state.repository.save(lost, b"unused")
    state.repository.save(found, b"unused")
    match = Match(lost_report_id=lost.id, found_item_id=found.id, score=0.95)
    assert state.matches.save(match)
    return match, headers[0], headers[1]


def reply(value: dict) -> types.GenerateContentResponse:
    """Return valid JSON as a Gemini SDK candidate response."""
    content = types.Content(parts=[types.Part(text=json.dumps(value))])
    return types.GenerateContentResponse(candidates=[types.Candidate(content=content)])


def test_verification_pass_and_question_cache(
    client: TestClient, claim: tuple[Match, dict[str, str], dict[str, str]], gemini_call: MagicMock,
) -> None:
    """Expose only safe questions and a generic passing result."""
    match, owner, finder = claim
    path = f"/matches/{match.id}/verify"
    gemini_call.side_effect = [
        reply({"topics": ["inside", "marking", "repair"]}),
        reply({"passed": True}),
    ]
    assert client.post(f"{path}/start", headers=finder).status_code == 404
    started = client.post(f"{path}/start", headers=owner)
    assert list(started.json()) == ["questions"]
    assert len(started.json()["questions"]) == 3
    assert client.post(f"{path}/start", headers=owner).json() == started.json()
    answered = client.post(f"{path}/answer", headers=owner, json=ANSWERS)
    assert answered.json() == {"passed": True, "message": "Ownership verified."}
    assert client.post(f"{path}/answer", headers=owner, json=ANSWERS).json() == answered.json()
    assert gemini_call.call_count == 2
    combined = started.text + answered.text + client.get("/activity").text
    assert all(clue not in combined for clue in CLUES)


def test_three_failures_lock_claimant(
    client: TestClient, claim: tuple[Match, dict[str, str], dict[str, str]], gemini_call: MagicMock,
) -> None:
    """Check that the fourth answer never reaches the judge."""
    match, owner, _ = claim
    path = f"/matches/{match.id}/verify"
    gemini_call.side_effect = [
        reply({"topics": ["inside", "marking", "repair"]}),
        *(reply({"passed": False}) for _ in range(3)),
    ]
    assert client.post(f"{path}/start", headers=owner).status_code == 200
    for _ in range(4):
        rejected = client.post(f"{path}/answer", headers=owner, json={"answers": ["red", "red", "red"]})
        assert rejected.json() == {"passed": False, "message": "Ownership could not be verified."}
    assert client.post(f"{path}/start", headers=owner).status_code == 423
    assert gemini_call.call_count == 4


def test_rate_limit(
    client: TestClient, claim: tuple[Match, dict[str, str], dict[str, str]], gemini_call: MagicMock,
) -> None:
    """Limit repeated requests even when questions are cached."""
    match, owner, _ = claim
    path = f"/matches/{match.id}/verify/start"
    gemini_call.return_value = reply({"topics": ["inside", "marking", "repair"]})
    for _ in range(client.app.state.settings.verification_rate_limit):
        assert client.post(path, headers=owner).status_code == 200
    blocked = client.post(path, headers=owner)
    assert blocked.status_code == 429
    assert blocked.headers["Retry-After"] == str(client.app.state.settings.rate_window_seconds)
    gemini_call.assert_called_once()
