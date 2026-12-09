"""Serve public image derivatives and authenticated originals."""

from uuid import UUID

from fastapi import APIRouter, HTTPException, Request, Response

from app.agents.privacy import placeholder
from app.models import Identity
from app.security import authenticate, issue_identity, limit_requests

router = APIRouter(tags=["Images and identity"])
PRIVATE_HEADERS = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}


@router.post("/identity", status_code=201)
def create_identity(request: Request, response: Response) -> Identity:
    """Issue a bearer credential for a new demo account."""
    limit_requests(request, "new_identity", request.app.state.settings.identity_rate_limit)
    response.headers["Cache-Control"] = "no-store"
    return issue_identity(request.app.state.repository)


@router.get("/found/{item_id}/image")
def preview(request: Request, item_id: UUID) -> Response:
    """Serve a redacted public copy, or a placeholder if withheld."""
    repository = request.app.state.repository
    record = repository.metadata(item_id)
    if record is None or record.kind != "found":
        raise HTTPException(404, "Found item does not exist.")
    image = repository.public_image(item_id)
    headers = {**PRIVATE_HEADERS, "X-Image-Status": "available" if image else "withheld"}
    return Response(image or placeholder(), media_type="image/png", headers=headers)


@router.get("/found/{item_id}/image/original")
def original(request: Request, item_id: UUID) -> Response:
    """Serve the original only to the finder who submitted it."""
    user = authenticate(request)
    repository = request.app.state.repository
    record = repository.metadata(item_id)
    if record is None or record.kind != "found" or record.owner_id != user:
        raise HTTPException(404, "Found item does not exist.")
    _, image = repository.get(item_id)
    return Response(image, media_type=record.image_type, headers=PRIVATE_HEADERS)
