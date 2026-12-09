"""FastAPI entry point and application lifecycle."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from google import genai
from google.genai.types import HttpOptions
from starlette.middleware.body_limit import RequestBodyLimitMiddleware

from app.agents.handover import HandoverAgent
from app.agents.intake import IntakeAgent
from app.agents.matching import MatchingAgent
from app.agents.notification import InAppChannel, NotificationAgent, SMTPChannel
from app.agents.verification import VerificationAgent
from app.config import Settings
from app.db import SQLiteItemRepository
from app.handover_store import HandoverStore
from app.match_store import MatchStore
from app.orchestrator import Orchestrator
from app.recovery import RecoveryWorkflow
from app.routes.activity import router as activity_router
from app.routes.images import router as image_router
from app.routes.matches import router as match_router
from app.routes.recovery import router as recovery_router
from app.routes.submissions import router
from app.routes.verification import router as verification_router
from app.routes.web import assets
from app.routes.web import router as web_router
from app.verification_store import VerificationStore


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build an application with one Gemini client and a SQLite repository."""
    settings = settings if settings is not None else Settings()

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        """Initialize storage and release the Gemini client on shutdown."""
        application.state.repository = SQLiteItemRepository(settings.database_path)
        application.state.matches = MatchStore(application.state.repository)
        application.state.verifications = VerificationStore(application.state.repository)
        application.state.orchestrator = Orchestrator(application.state.repository)
        pickup_store = HandoverStore(application.state.repository)
        application.state.handover = HandoverAgent(settings, pickup_store)
        application.state.notifications = InAppChannel(application.state.repository)
        application.state.recovery = RecoveryWorkflow(
            application.state.orchestrator, application.state.handover,
            NotificationAgent(application.state.notifications, SMTPChannel(settings)),
        )
        configured_key = settings.gemini_api_key
        key = configured_key.get_secret_value().strip() if configured_key else ""
        application.state.intake_agent = None
        application.state.verification_agent = None
        if not key:
            yield
            return
        with genai.Client(
            api_key=key, vertexai=False, http_options=HttpOptions(timeout=settings.gemini_timeout_ms)
        ) as client:
            application.state.intake_agent = IntakeAgent(
                client, settings.gemini_model, application.state.repository
            )
            matching = MatchingAgent(
                client, settings, application.state.repository, application.state.matches,
                application.state.recovery.matched,
            )
            application.state.orchestrator.match = matching.run
            application.state.verification_agent = VerificationAgent(
                client, settings, application.state.verifications
            )
            yield

    application = FastAPI(title="Lost & Found Detective", lifespan=lifespan)
    application.state.settings = settings
    # Leave room for the form fields and multipart framing around the image.
    application.add_middleware(
        RequestBodyLimitMiddleware, max_body_size=settings.max_image_bytes + settings.multipart_overhead_bytes,
    )
    application.include_router(router)
    application.include_router(activity_router)
    application.include_router(image_router)
    application.include_router(match_router)
    application.include_router(verification_router)
    application.include_router(recovery_router)
    application.include_router(web_router)
    application.mount("/assets", assets, name="assets")

    @application.exception_handler(Exception)
    async def unexpected_error(_request: Request, _exc: Exception) -> JSONResponse:
        """Return a generic response for unexpected failures."""
        return JSONResponse(status_code=500, content={"detail": "Something went wrong. Try again later."})

    @application.exception_handler(RequestValidationError)
    async def validation_error(_request: Request, exc: RequestValidationError) -> JSONResponse:
        """Identify invalid fields without echoing submitted data."""
        detail = [
            {"loc": error["loc"], "msg": error["msg"], "type": error["type"]}
            for error in exc.errors()
        ]
        return JSONResponse(status_code=422, content={"detail": detail})

    return application


app = create_app()
