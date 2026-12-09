"""Validate and process multipart lost and found submissions."""

from datetime import UTC, datetime
from io import BytesIO
from pathlib import PurePath
from typing import Annotated
from uuid import uuid4

from fastapi import (
    APIRouter,
    BackgroundTasks,
    File,
    Form,
    HTTPException,
    Request,
    Response,
    UploadFile,
    status,
)
from PIL import Image
from pydantic import AwareDatetime

from app.agents.intake import IntakeAgent, IntakeError, fallback_analysis
from app.agents.privacy import public_copy
from app.config import DEFAULT_MAX_IMAGE_BYTES, DEFAULT_MAX_IMAGE_PIXELS
from app.db import ItemRepository
from app.limits import photo_limit_message
from app.models import (
    Description,
    FoundItem,
    ImageType,
    IntakeReceipt,
    Latitude,
    Location,
    Longitude,
    LostReport,
    Position,
)
from app.orchestrator import Orchestrator
from app.security import authenticate, issue_identity, limit_requests

MAX_IMAGE_BYTES = DEFAULT_MAX_IMAGE_BYTES
IMAGE_TYPES: dict[str, ImageType] = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
}

DescriptionField = Annotated[Description, Form(description="Describe the item and its visible features.")]
LocationField = Annotated[Location, Form(description="Where the item was lost or found.")]
TimestampField = Annotated[AwareDatetime, Form(description="Date and time of the event, with a timezone.")]
ImageField = Annotated[UploadFile, File(description="A JPEG or PNG image up to 5 MB.")]
LatitudeField = Annotated[Latitude | None, Form(description="Latitude of the event.")]
LongitudeField = Annotated[Longitude | None, Form(description="Longitude of the event.")]

router = APIRouter(tags=["Intake"])


def validate_image(
    upload: UploadFile, max_bytes: int = MAX_IMAGE_BYTES, max_pixels: int = DEFAULT_MAX_IMAGE_PIXELS,
) -> tuple[bytes, ImageType]:
    """Check the file size, extension, declared type, and decoded image."""
    if upload.size is not None and upload.size > max_bytes:
        raise HTTPException(413, photo_limit_message(max_bytes))
    data = upload.file.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise HTTPException(413, photo_limit_message(max_bytes))

    image_type = IMAGE_TYPES.get(PurePath(upload.filename or "").suffix.lower())
    if image_type is None or upload.content_type != image_type:
        raise HTTPException(
            415, "Upload a JPEG or PNG image with the matching file extension and content type."
        )

    expected_format = "JPEG" if image_type == "image/jpeg" else "PNG"
    try:
        with Image.open(BytesIO(data), formats=[expected_format]) as image:
            if image.width * image.height > max_pixels:
                raise HTTPException(422, "Image has too many pixels.")
            image.load()
    except Image.DecompressionBombError as exc:
        raise HTTPException(422, "Image has too many pixels.") from exc
    except (OSError, ValueError, SyntaxError) as exc:
        raise HTTPException(415, "Upload a valid JPEG or PNG image.") from exc
    return data, image_type


def _submit(
    record_type: type[LostReport] | type[FoundItem],
    request: Request,
    response: Response,
    background: BackgroundTasks,
    description: Description,
    location: Location,
    occurred_at: AwareDatetime,
    image: UploadFile,
    latitude: float | None,
    longitude: float | None,
) -> IntakeReceipt:
    """Analyze and store one validated submission."""
    settings = request.app.state.settings
    user = authenticate(request, optional=True)
    limit_requests(request, "submission_peer", settings.submission_rate_limit)
    if user is not None:
        limit_requests(request, "submission_account", settings.submission_rate_limit, user)
    if occurred_at > datetime.now(UTC):
        raise HTTPException(422, "Choose a date and time in the past.")
    data, image_type = validate_image(image, settings.max_image_bytes, settings.max_image_pixels)
    if (latitude is None) != (longitude is None):
        raise HTTPException(422, "Provide both latitude and longitude.")
    position = Position(latitude=latitude, longitude=longitude) if latitude is not None else None
    agent: IntakeAgent | None = request.app.state.intake_agent
    if agent is None:
        raise HTTPException(503, "Image analysis is unavailable. Try again later.")
    item_id = uuid4()
    orchestrator: Orchestrator = request.app.state.orchestrator
    with orchestrator.step("intake", item_id) as outcome:
        try:
            details = agent.analyze(data, image_type, description)
        except IntakeError as exc:
            # Keep the report: matching still works on the description, and found
            # photos stay withheld because no sensitive regions were verified.
            details = fallback_analysis(description)
            outcome.degraded = True
            if exc.reason:
                response.headers["X-Analysis-Reason"] = exc.reason
            response.headers["X-Analysis-Mode"] = "description-only"

    repository: ItemRepository = request.app.state.repository
    identity = issue_identity(repository) if user is None else None
    if identity is not None:
        response.headers["Cache-Control"] = "no-store"
    record = record_type(
        id=item_id,
        description=description,
        location=location,
        occurred_at=occurred_at,
        image_type=image_type,
        details=details,
        owner_id=identity.user_id if identity else user,
        position=position,
    )
    public_image = None
    if record.kind == "found":
        with orchestrator.step("privacy", item_id):
            public_image = public_copy(data, details.sensitive_regions)
    repository.save(record, data, public_image)
    background.add_task(orchestrator.process, record.id)
    return IntakeReceipt(
        id=record.id, kind=record.kind, received_at=record.received_at,
        details=details.public_details(), identity=identity,
        analysis="description-only" if outcome.degraded else "full",
    )


@router.post("/lost", status_code=status.HTTP_201_CREATED)
def report_lost(
    request: Request,
    response: Response,
    background: BackgroundTasks,
    description: DescriptionField,
    location: LocationField,
    occurred_at: TimestampField,
    image: ImageField,
    latitude: LatitudeField = None,
    longitude: LongitudeField = None,
) -> IntakeReceipt:
    """Submit a report for an item you lost."""
    return _submit(
        LostReport, request, response, background, description, location, occurred_at,
        image, latitude, longitude,
    )


@router.post("/found", status_code=status.HTTP_201_CREATED)
def report_found(
    request: Request,
    response: Response,
    background: BackgroundTasks,
    description: DescriptionField,
    location: LocationField,
    occurred_at: TimestampField,
    image: ImageField,
    latitude: LatitudeField = None,
    longitude: LongitudeField = None,
) -> IntakeReceipt:
    """Submit a report for an item you found."""
    return _submit(
        FoundItem, request, response, background, description, location, occurred_at,
        image, latitude, longitude,
    )
