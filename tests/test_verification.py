"""Exercise cached questions, private judgments, locking and rate limiting."""

import json
from contextlib import closing
from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock
from urllib.parse import parse_qs, urlparse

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


def test_pickup_hash_expiry_and_recovery(
    client: TestClient, claim: tuple[Match, dict[str, str], dict[str, str]],
    gemini_call: MagicMock, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Pass a claim, expire a code, and resolve two items using a replacement code."""
    match, owner, finder = claim
    state = client.app.state
    current = datetime(2026, 12, 1, 10, tzinfo=UTC)
    monkeypatch.setattr(state.handover, "clock", lambda: current)
    gemini_call.side_effect = [
        reply({"topics": ["inside", "marking", "repair"]}),
        reply({"passed": True}),
    ]
    prefix = f"/matches/{match.id}"
    assert client.post(f"{prefix}/verify/start", headers=owner).status_code == 200
    assert client.post(f"{prefix}/verify/answer", headers=owner, json=ANSWERS).json()["passed"]
    pickup = client.get(f"{prefix}/handover", headers=owner).json()
    assert pickup["role"] == "owner"
    calendar = urlparse(pickup["calendar_url"])
    assert calendar.hostname == "calendar.google.com"
    assert parse_qs(calendar.query)["location"] == [pickup["pickup_point"]]

    path = f"/handover/{pickup['id']}"
    assert client.post(f"{path}/code", headers=finder).status_code == 404
    issued = client.post(f"{path}/code", headers=owner)
    assert issued.headers["Cache-Control"] == "no-store"
    code = issued.json()["code"]
    with closing(state.repository.connect()) as connection:
        row = connection.execute("SELECT otp_hash FROM handovers WHERE id = ?", (pickup["id"],)).fetchone()
        assert len(row["otp_hash"]) == 64
        assert row["otp_hash"] != code

    assert client.post(f"{path}/confirm", headers=owner, json={"code": code}).status_code == 404
    bad_code = ("111111" if code != "111111" else "000000")
    assert client.post(f"{path}/confirm", headers=finder, json={"code": bad_code}).status_code == 409
    current += timedelta(minutes=state.settings.handover_otp_minutes)
    assert client.post(f"{path}/confirm", headers=finder, json={"code": code}).status_code == 409

    code = client.post(f"{path}/code", headers=owner).json()["code"]
    confirmed = client.post(f"{path}/confirm", headers=finder, json={"code": code})
    assert confirmed.status_code == 200
    assert confirmed.json()["resolved_at"] is not None
    assert client.post(f"{path}/confirm", headers=finder, json={"code": code}).status_code == 409
    with closing(state.repository.connect()) as connection:
        assert connection.execute("SELECT SUM(active) FROM matching_index").fetchone()[0] == 0
        assert connection.execute("SELECT otp_hash FROM handovers").fetchone()[0] is None
    notices = client.get("/notifications", headers=finder)
    assert {entry["event"] for entry in notices.json()} == {
        "verification_passed", "handover_scheduled", "item_returned",
    }
    assert code not in notices.text
    assert code not in client.get("/activity").text


def test_transient_judge_failure_is_retried(
    client: TestClient, claim: tuple[Match, dict[str, str], dict[str, str]], gemini_call: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Retry 429 and 5xx replies for questions and judgment instead of failing the claim."""
    from google.genai.errors import APIError

    monkeypatch.setattr("app.agents.gemini.sleep", lambda _delay: None)
    match, owner, _ = claim
    path = f"/matches/{match.id}/verify"
    busy = APIError(429, {"error": {"message": "busy", "code": 429}})
    down = APIError(503, {"error": {"message": "down", "code": 503}})
    gemini_call.side_effect = [busy, reply({"topics": ["inside", "marking", "repair"]}), down, reply({"passed": True})]
    assert client.post(f"{path}/start", headers=owner).status_code == 200
    answered = client.post(f"{path}/answer", headers=owner, json=ANSWERS)
    assert answered.json() == {"passed": True, "message": "Ownership verified."}
    assert gemini_call.call_count == 4


def test_permanent_judge_failure_is_not_retried(
    client: TestClient, claim: tuple[Match, dict[str, str], dict[str, str]], gemini_call: MagicMock,
) -> None:
    """A rejected request fails once with the generic message."""
    from google.genai.errors import APIError

    match, owner, _ = claim
    gemini_call.side_effect = APIError(400, {"error": {"message": "bad", "code": 400}})
    response = client.post(f"/matches/{match.id}/verify/start", headers=owner)
    assert response.status_code == 502
    assert gemini_call.call_count == 1
