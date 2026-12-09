"""Serve accessible browser pages and the signed-in user's report list."""

from pathlib import Path
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Request, Response
from fastapi.templating import Jinja2Templates
from pydantic import AwareDatetime, BaseModel
from starlette.staticfiles import StaticFiles

from app.security import authenticate
from app.startup_demo import sample_matches

WEB_ROOT = Path(__file__).resolve().parents[1] / "web"
templates = Jinja2Templates(directory=WEB_ROOT / "templates")
assets = StaticFiles(directory=WEB_ROOT / "static")
router = APIRouter(include_in_schema=False)
PAGES = {
    "/": ("home", "Find what went missing"),
    "/demo": ("demo", "Sample Matches"),
    "/report/lost": ("report", "Report Lost"),
    "/report/found": ("report", "Report Found"),
    "/my-matches": ("matches", "My Matches"),
    "/claim": ("claim", "Verify ownership"),
    "/pickup": ("pickup", "Handover"),
    "/agent-activity": ("activity", "Agent Activity Log"),
}


class OwnReport(BaseModel):
    """Report metadata shown in the account's picker."""

    id: UUID
    kind: Literal["lost", "found"]
    location: str
    occurred_at: AwareDatetime


@router.get("/my/reports")
def my_reports(request: Request) -> list[OwnReport]:
    """List the signed-in account's own reports."""
    user = authenticate(request)
    assert user is not None
    state = request.app.state
    return [
        OwnReport.model_validate(report, from_attributes=True)
        for report in state.repository.owned_reports(user, state.settings.report_list_limit)
    ]


def render_page(request: Request) -> Response:
    """Render a page with escaped settings and a restrictive content policy."""
    path = request.url.path
    page, title = PAGES[path]
    settings = request.app.state.settings
    maps_key = settings.maps_browser_key.get_secret_value() if settings.maps_browser_key else ""
    response = templates.TemplateResponse(
        request, f"{page}.html",
        {
            "page": page, "path": path, "title": title,
            "kind": "found" if path == "/report/found" else "lost",
            "maps_key": maps_key if page in {"report", "matches"} else "",
            "map_id": settings.maps_map_id,
            "map_lat": settings.maps_center_latitude,
            "map_lon": settings.maps_center_longitude,
            "max_image_bytes": settings.max_image_bytes,
            "image_limit": f"{settings.max_image_bytes / (1024 * 1024):g} MB",
            "demo_enabled": settings.seed_on_start,
            "samples": sample_matches(request.app.state.repository) if page == "demo" and settings.seed_on_start else [],
            "navigation": [
                (url, label) for url, (_, label) in PAGES.items()
                if url != "/" and (url != "/demo" or settings.seed_on_start)
            ],
        },
    )
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; base-uri 'none'; frame-ancestors 'none'; object-src 'none'; "
        "script-src 'self' https://*.googleapis.com https://*.gstatic.com; "
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
        "font-src 'self' https://fonts.gstatic.com; "
        "img-src 'self' data: blob: https://*.googleapis.com https://*.gstatic.com https://*.google.com; "
        "connect-src 'self' https://*.googleapis.com https://*.gstatic.com https://*.google.com; "
        "worker-src 'self' blob:; form-action 'self'"
    )
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    return response


for page_path in PAGES:
    router.add_api_route(page_path, render_page, methods=["GET"])
