"""Read sanitized agent activity."""

from uuid import UUID

from fastapi import APIRouter, Request

from app.models import AgentRun

router = APIRouter(tags=["Activity"])


@router.get("/activity")
def activity(request: Request) -> list[AgentRun]:
    """List the latest activity across submissions."""
    return request.app.state.repository.activity(request.app.state.settings.activity_limit)


@router.get("/activity/{item_id}")
def item_activity(request: Request, item_id: UUID) -> list[AgentRun]:
    """List the latest activity for a particular item."""
    return request.app.state.repository.activity(request.app.state.settings.activity_limit, item_id)
