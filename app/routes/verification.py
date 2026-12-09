"""Handle owner-only question and answer requests."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field, StringConstraints

from app.agents.gemini import GeminiError
from app.agents.verification import VerificationAgent
from app.models import Match
from app.security import authenticate

router = APIRouter(tags=["Verification"])


class ClaimAnswers(BaseModel):
    """The claimant supplies an answer to each displayed question."""

    answers: list[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]] = Field(
        min_length=3, max_length=3
    )


class Questions(BaseModel):
    """The only response data for a successful start."""

    questions: list[str]


class ClaimResult(BaseModel):
    """A generic result without per-question feedback."""

    passed: bool
    message: str


def _claim_context(
    request: Request, match_id: UUID, action: str,
) -> tuple[VerificationAgent, Match, UUID, list[str]]:
    """Authorize the claimant and apply a per-action rate limit."""
    user = authenticate(request)
    assert user is not None
    state = request.app.state
    match = state.matches.get(match_id)
    lost = state.repository.metadata(match.lost_report_id) if match else None
    if match is None or lost is None or lost.owner_id != user:
        raise HTTPException(404, "Match does not exist.")
    settings = state.settings
    if not state.verifications.consume_rate(
        user, action, settings.verification_rate_limit, settings.rate_window_seconds,
    ):
        raise HTTPException(
            429, "Too many verification requests. Try again later.",
            headers={"Retry-After": str(settings.rate_window_seconds)},
        )
    found = state.repository.metadata(match.found_item_id)
    if found is None or not found.details.hidden_details:
        raise HTTPException(409, "Ownership verification is unavailable for this match.")
    if state.verification_agent is None:
        raise HTTPException(503, "Ownership verification is temporarily unavailable.")
    return state.verification_agent, match, user, found.details.hidden_details


@router.post("/matches/{match_id}/verify/start")
def start(request: Request, match_id: UUID) -> Questions:
    """Return three safe questions for the lost report owner."""
    agent, match, user, clues = _claim_context(request, match_id, "verify_start")
    if agent.store.status(match.id, user) == "locked":
        raise HTTPException(423, "Ownership verification is locked.")
    try:
        with request.app.state.orchestrator.step("verification", match.found_item_id):
            return Questions(questions=agent.start(match, user, clues))
    except GeminiError as exc:
        raise HTTPException(502, "Ownership verification is temporarily unavailable.") from exc


@router.post("/matches/{match_id}/verify/answer")
def answer(request: Request, match_id: UUID, payload: ClaimAnswers) -> ClaimResult:
    """Judge a claim without returning any correct answers or individual grades."""
    agent, match, user, clues = _claim_context(request, match_id, "verify_answer")
    recovery = request.app.state.recovery
    if agent.store.status(match.id, user) == "verified":
        return _result(recovery.verified(match, user))
    questions = agent.store.questions(match.id, user)
    if questions is None:
        raise HTTPException(409, "Start ownership verification first.")
    try:
        with request.app.state.orchestrator.step("verification", match.found_item_id):
            passed = agent.answer(match, user, clues, questions, payload.answers)
    except GeminiError as exc:
        raise HTTPException(502, "Ownership verification is temporarily unavailable.") from exc
    return _result(bool(passed and recovery.verified(match, user)))


def _result(passed: bool) -> ClaimResult:
    """Keep the result generic even when pickup cannot be reserved."""
    return ClaimResult(
        passed=passed, message="Ownership verified." if passed else "Ownership could not be verified.",
    )
