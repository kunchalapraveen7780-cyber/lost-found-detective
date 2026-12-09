"""Deterministic Gemini replacement that scores evidence without ground truth."""

import json
import re
from typing import Any

from google.genai import types

from scripts.scenarios import PRIVATE_SEPARATOR

WORDS = re.compile(r"[a-z0-9]+")
COMMON_WORDS = {"a", "an", "and", "in", "is", "the", "with", "under", "inside", "near"}
COLORS = {"amber", "black", "brown", "burgundy", "cream", "gray", "green", "midnight",
          "navy", "orange", "purple", "red", "silver", "teal"}


def words(text: str) -> set[str]:
    """Normalize words for deterministic similarity and clue comparison."""
    return set(WORDS.findall(text.casefold())) - COMMON_WORDS


def _intake(description: str) -> dict[str, Any]:
    visible, _, private = description.partition(PRIVATE_SEPARATOR)
    category, _, details = visible.partition(".")
    color = next((word for word in WORDS.findall(details.casefold()) if word in COLORS), None)
    return {
        "category": category.strip().lower(), "color": color, "brand": None,
        "unique_marks": [], "hidden_details": private.split("; ") if private else [], "sensitive_regions": [],
    }


def _rank(texts: list[str]) -> dict[str, list[dict]]:
    pairs = json.loads(texts[0])
    reports = {report["id"]: report for report in map(json.loads, texts[1:])}
    rankings = []
    for pair in pairs:
        lost = words(reports[pair["lost"]]["description"].partition(PRIVATE_SEPARATOR)[0])
        found = words(reports[pair["found"]]["description"].partition(PRIVATE_SEPARATOR)[0])
        likeness = len(lost & found) / max(len(lost | found), 1)
        rankings.append({
            "pair": pair["pair"], "similarity": likeness,
            "reason": "Similar descriptions" if likeness >= 0.65 else "Mixed similarities",
        })
    return {"rankings": rankings}


def _judge(payload: dict) -> dict[str, bool]:
    answers = [words(answer) for _, answer in payload["claim"]]
    corroborated = sum(
        any(words(clue) <= answer for answer in answers)
        for clue in payload["evidence"]
    )
    return {"passed": corroborated >= 2}


def generate_content(**kwargs: Any) -> types.GenerateContentResponse:
    """Respond to the real SDK call shape without making network requests."""
    fields = kwargs["config"].response_json_schema["properties"]
    texts = [part.text for part in kwargs["contents"] if part.text is not None]
    if "category" in fields:
        output = _intake(texts[0])
    elif "rankings" in fields:
        output = _rank(texts)
    elif "topics" in fields:
        output = {"topics": ["inside", "marking", "repair"]}
    elif "passed" in fields:
        output = _judge(json.loads(texts[0]))
    else:
        raise ValueError("Unexpected request to the demo Gemini mock.")
    content = types.Content(parts=[types.Part(text=json.dumps(output))])
    return types.GenerateContentResponse(candidates=[types.Candidate(content=content)])
