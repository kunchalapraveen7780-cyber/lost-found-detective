"""FastAPI entry point and application lifecycle."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, closing
from os import getenv
from sqlite3 import Error as SQLiteError

import libsql
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from google import genai
from google.genai.types import HttpOptions
from starlette.middleware.base import RequestResponseEndpoint

from app.agents.handover import HandoverAgent
from app.agents.intake import IntakeAgent
from app.agents.matching import MatchingAgent
from app.agents.notification import InAppChannel, NotificationAgent, SMTPChannel
from app.agents.verification import VerificationAgent
from app.config import Settings
from app.db import SQLiteItemRepository
from app.handover_store import HandoverStore
from app.limits import JSONBodyLimitMiddleware, photo_limit_message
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
from app.shared_db import SharedConnection
from app.startup_demo import seed_demo
from app.verification_store import VerificationStore


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build an application with one Gemini client and a SQLite repository."""
    settings = settings if settings is not None else Settings()

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        """Initialize storage and release the Gemini client on shutdown."""
        uploads = settings.uploads_path if settings.uploads_path is not None else settings.database_path.parent / "uploads"
        for folder in (uploads / "private", uploads / "public"):
            folder.mkdir(parents=True, exist_ok=True)
        def shared_connection() -> SharedConnection:
            assert settings.turso_database_url and settings.turso_auth_token
            return SharedConnection(libsql.connect(
                settings.turso_database_url, auth_token=settings.turso_auth_token.get_secret_value(),
            ))

        application.state.repository = SQLiteItemRepository(
            settings.database_path, shared_connection if settings.turso_database_url else None,
        )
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
        if settings.seed_on_start:
            seed_demo(application.state.repository)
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
        JSONBodyLimitMiddleware, max_body_size=settings.max_image_bytes + settings.multipart_overhead_bytes,
        message=photo_limit_message(settings.max_image_bytes),
    )
    application.include_router(router)
    application.include_router(activity_router)
    application.include_router(image_router)
    application.include_router(match_router)
    application.include_router(verification_router)
    application.include_router(recovery_router)
    application.include_router(web_router)
    application.mount("/assets", assets, name="assets")

    @application.middleware("http")
    async def security_headers(request: Request, call_next: RequestResponseEndpoint) -> Response:
        """Apply common browser protections to API and HTML responses."""
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        if request.url.path not in {"/docs", "/redoc", "/docs/oauth2-redirect"}:
            response.headers.setdefault("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'")
        if request.headers.get("Authorization"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @application.get("/health")
    def health(request: Request) -> dict[str, str]:
        """Report whether the database is ready without calling external services."""
        try:
            with closing(request.app.state.repository.connect()) as connection:
                connection.execute("SELECT 1 FROM submissions LIMIT 1").fetchone()
        except (SQLiteError, libsql.Error) as exc:
            raise HTTPException(503, "Database is not ready.") from exc
        if settings.turso_database_url:
            return {"status": "ok", "storage": "shared-libsql"}
        if getenv("VERCEL") == "1":
            return {"status": "ok", "storage": "instance-local-sqlite"}
        return {"status": "ok"}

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
