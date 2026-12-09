"""Verify geo-temporal filtering, scoring, batching, caching, and owner access."""

import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from google import genai
from google.genai import types

from app.agents.matching import (
    MatchingAgent,
    Ranking,
    filter_candidate,
    haversine,
    scored_match,
)
from app.config import Settings
from app.db import SQLiteItemRepository
from app.match_store import MatchStore
from app.models import FoundItem, IntakeResult, LostReport, Position

WHEN = datetime(2026, 12, 1, 10, tzinfo=UTC)


def record(kind: str, hours: float = 0, longitude: float = 80, category: str = "wallet") -> LostReport | FoundItem:
    """Create a stored item suitable for a matching test."""
    cls = LostReport if kind == "lost" else FoundItem
    return cls(
        description=f"{kind} {category}", location="Library",
        occurred_at=WHEN + timedelta(hours=hours),
        position=Position(latitude=13, longitude=longitude), image_type="image/png",
        details=IntakeResult(
            category=category, color="blue", brand=None, unique_marks=[], hidden_details=["private clue"],
        ),
    )


def gemini_response(value: dict) -> types.GenerateContentResponse:
    """Wrap mock output in the actual SDK response."""
    content = types.Content(parts=[types.Part(text=json.dumps(value))])
    return types.GenerateContentResponse(candidates=[types.Candidate(content=content)])


def test_filter_and_score(settings: Settings) -> None:
    """Reject impossible pairs and compute the configured weighted score."""
    lost = record("lost")
    for found in (
        record("found", -1), record("found", 169), record("found", longitude=81),
        record("found", category="phone"),
    ):
        assert filter_candidate(lost, found, settings) is None
    candidate = filter_candidate(lost, record("found", 84), settings)
    assert candidate is not None
    ranking = Ranking(pair=0, similarity=0.8, reason="Similar descriptions")
    match = scored_match(candidate, ranking, settings)
    assert match.score == pytest.approx(0.7 * 0.8 + 0.15 * 0.5 + 0.15)
    assert "84.0 hours later" in match.explanation
    assert haversine(Position(latitude=0, longitude=179.9), Position(latitude=0, longitude=-179.9)) == (
        pytest.approx(22.24, rel=0.001)
    )


def test_ranking_batches_and_caches_low_scores(gemini_call: MagicMock, settings: Settings) -> None:
    """Rank the best two candidates in one call and reuse both judgments."""
    settings = settings.model_copy(update={"match_top_k": 2})
    repository = SQLiteItemRepository(settings.database_path)
    store = MatchStore(repository)
    lost, first, second = record("lost"), record("found", 1), record("found", 4)
    for item in (lost, first, second, record("found", 30), record("found", -1)):
        repository.save(item, b"unused")
    gemini_call.return_value = gemini_response({
        "rankings": [
            {"pair": 0, "similarity": 0.96, "reason": "Matching visible features"},
            {"pair": 1, "similarity": 0.04, "reason": "Different visible features"},
        ],
    })
    with genai.Client(api_key="test-key", vertexai=False) as sdk:
        agent = MatchingAgent(sdk, settings, repository, store)
        agent.run(lost.id)
        agent.run(lost.id)
    gemini_call.assert_called_once()
    evidence = gemini_call.call_args.kwargs["contents"]
    assert len(json.loads(evidence[0].text)) == 2
    assert "private clue" not in str(evidence)
    assert [match.found_item_id for match in store.for_lost(lost.id)] == [first.id]
    assert store.ranking(lost.id, second.id, settings.gemini_model)


def test_new_found_item_matches_in_background(
    client: TestClient, gemini_call: MagicMock, image_bytes: Callable[[str], bytes],
) -> None:
    """Match automatically after multipart intake and enforce report ownership."""
    intake = gemini_call.return_value
    lost_intake = json.loads(intake.candidates[0].content.parts[0].text)
    lost_intake["sensitive_regions"] = []
    intake = gemini_response(lost_intake)
    gemini_call.side_effect = [
        intake, intake, gemini_response({
            "rankings": [{"pair": 0, "similarity": 0.98, "reason": "Similar color and shape"}],
        }),
    ]
    form = {
        "description": "Blue wallet", "location": "Library", "occurred_at": WHEN.isoformat(),
        "latitude": 13, "longitude": 80,
    }
    files = {"image": ("wallet.png", image_bytes("PNG"), "image/png")}
    lost = client.post("/lost", data=form, files=files)
    assert lost.status_code == 201, lost.text
    found = client.post(
        "/found", data={**form, "description": "Found a blue wallet", "occurred_at": (WHEN + timedelta(hours=1)).isoformat()},
        files=files,
    )
    assert found.status_code == 201, found.text
    assert gemini_call.call_count == 3
    ranking_parts = gemini_call.call_args.kwargs["contents"]
    assert sum(part.inline_data is not None for part in ranking_parts) == 2
    path = f"/lost/{UUID(lost.json()['id'])}/matches"
    assert client.get(path).status_code == 401
    other = found.json()["identity"]["token"]
    assert client.get(path, headers={"Authorization": f"Bearer {other}"}).status_code == 404
    finder_inbox = client.get("/notifications", headers={"Authorization": f"Bearer {other}"})
    assert [notice["event"] for notice in finder_inbox.json()] == ["finder_match"]
    owner = lost.json()["identity"]["token"]
    result = client.get(path, headers={"Authorization": f"Bearer {owner}"})
    assert result.status_code == 200
    (match,) = result.json()
    assert match["found_item_id"] == found.json()["id"]
    assert match["breakdown"]["hours_apart"] == 1
    inbox = client.get("/notifications", headers={"Authorization": f"Bearer {owner}"})
    assert [entry["event"] for entry in inbox.json()] == ["match_found"]
