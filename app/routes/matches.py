"""Expose match explanations to the lost report's owner."""

from uuid import UUID

from fastapi import APIRouter, HTTPException, Request

from app.models import MatchView
from app.security import authenticate

router = APIRouter(tags=["Matches"])


@router.get("/lost/{item_id}/matches")
def list_matches(request: Request, item_id: UUID) -> list[MatchView]:
    """List ranked matches and map coordinates for a report you own."""
    user = authenticate(request)
    repository = request.app.state.repository
    report = repository.metadata(item_id)
    if report is None or report.kind != "lost" or report.owner_id != user:
        raise HTTPException(404, "Lost report does not exist.")
    if report.position is None:
        return []
    views = []
    matches = request.app.state.matches.for_lost(item_id)
    records = repository.metadata_many([match.found_item_id for match in matches])
    for match in matches:
        found = records.get(match.found_item_id)
        if found and found.position:
            views.append(MatchView(
                **match.model_dump(), lost_position=report.position, found_position=found.position,
            ))
    return views
