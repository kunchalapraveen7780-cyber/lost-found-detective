"""Read in-app notifications and manage pickup for verified participants."""

from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import AwareDatetime, BaseModel, StringConstraints

from app.agents.handover import calendar_url
from app.agents.notification import Event
from app.handover_store import Handover
from app.security import authenticate

router = APIRouter(tags=["Recovery"])
OTP = Annotated[str, StringConstraints(pattern=r"^[0-9]{6}$")]


class Pickup(BaseModel):
    """Pickup details with capabilities for the current participant."""

    id: UUID
    role: Literal["owner", "finder"]
    pickup_point: str
    starts_at: AwareDatetime
    ends_at: AwareDatetime
    resolved_at: AwareDatetime | None
    calendar_url: str


class ConfirmCode(BaseModel):
    """Six digits submitted by the finder."""

    code: OTP


class IssuedCode(ConfirmCode):
    """One-time receipt for a code the owner shows at pickup."""

    expires_at: AwareDatetime


class InboxMessage(BaseModel):
    """A notification without the recipient account identifier."""

    id: UUID
    event: Event
    reference_id: UUID
    message: str
    created_at: AwareDatetime


def _participant(request: Request, handover: Handover | None) -> tuple[Handover, UUID]:
    """Restrict pickup details to the two participants."""
    user = authenticate(request)
    if handover is None or user not in (handover.owner_id, handover.finder_id):
        raise HTTPException(404, "Pickup does not exist.")
    return handover, user


def _role(
    request: Request, handover_id: UUID, role: Literal["owner", "finder"], action: str,
) -> Handover:
    """Check the caller's role and rate limit code operations."""
    state = request.app.state
    handover, user = _participant(request, state.handover.store.get(handover_id))
    expected = handover.owner_id if role == "owner" else handover.finder_id
    if user != expected:
        raise HTTPException(404, "Pickup does not exist.")
    settings = state.settings
    if not state.verifications.consume_rate(
        user, action, settings.handover_rate_limit, settings.rate_window_seconds,
    ):
        raise HTTPException(
            429, "Too many pickup requests. Try again later.",
            headers={"Retry-After": str(settings.rate_window_seconds)},
        )
    return handover


def _view(handover: Handover, user: UUID) -> Pickup:
    """Expose a participant view without OTP internals or account identifiers."""
    return Pickup(
        id=handover.id, role="owner" if user == handover.owner_id else "finder",
        pickup_point=handover.pickup_point, starts_at=handover.starts_at, ends_at=handover.ends_at,
        resolved_at=handover.resolved_at, calendar_url=calendar_url(handover),
    )


@router.get("/notifications")
def inbox(request: Request, user: UUID | None = None) -> list[InboxMessage]:
    """Read only the signed-in account's inbox."""
    account = authenticate(request)
    if user is not None and user != account:
        raise HTTPException(404, "Inbox does not exist.")
    state = request.app.state
    return [
        InboxMessage.model_validate(item, from_attributes=True)
        for item in state.notifications.inbox(account, state.settings.notification_limit)
    ]


@router.get("/matches/{match_id}/handover")
def match_pickup(request: Request, match_id: UUID) -> Pickup:
    """Look up the pickup associated with an already verified match."""
    handover, user = _participant(request, request.app.state.handover.store.for_match(match_id))
    return _view(handover, user)


@router.get("/handover/{handover_id}")
def pickup(request: Request, handover_id: UUID) -> Pickup:
    """Read pickup information and the Google Calendar link."""
    handover, user = _participant(request, request.app.state.handover.store.get(handover_id))
    return _view(handover, user)


@router.post("/handover/{handover_id}/code")
def issue_code(request: Request, response: Response, handover_id: UUID) -> IssuedCode:
    """Issue or replace the one-time code, for the owner only."""
    handover = _role(request, handover_id, "owner", "handover_issue")
    state = request.app.state
    with state.orchestrator.step("handover", handover.found_id):
        issued = state.handover.issue(handover)
    if issued is None:
        raise HTTPException(409, "Pickup already resolved.")
    response.headers["Cache-Control"] = "no-store"
    return IssuedCode(code=issued[0], expires_at=issued[1])


@router.post("/handover/{handover_id}/confirm")
def confirm(request: Request, handover_id: UUID, payload: ConfirmCode) -> Pickup:
    """Redeem the pickup code once, for the finder only."""
    handover = _role(request, handover_id, "finder", "handover_confirm")
    state = request.app.state
    with state.orchestrator.step("handover", handover.found_id):
        accepted = state.handover.confirm(handover, payload.code)
    if not accepted:
        raise HTTPException(409, "Pickup code was not accepted.")
    state.recovery.returned(handover)
    resolved = state.handover.store.get(handover.id)
    assert resolved is not None
    return _view(resolved, handover.finder_id)
