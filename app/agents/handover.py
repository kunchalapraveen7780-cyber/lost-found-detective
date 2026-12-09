"""Schedule pickup, issue a short-lived code, and build a Calendar link."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from hmac import digest
from math import ceil
from secrets import randbelow, token_bytes
from urllib.parse import urlencode
from uuid import UUID

from app.config import Settings
from app.handover_store import Handover, HandoverStore
from app.models import Match, utc_now


class HandoverAgent:
    """Coordinate one pickup and protect its code with a keyed hash."""

    def __init__(
        self, settings: Settings, store: HandoverStore, clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self.settings = settings
        self.store = store
        self.clock = clock
        configured = settings.handover_otp_secret
        key = configured.get_secret_value() if configured else ""
        self._key = key.encode() if key else token_bytes(32)

    def schedule(self, match: Match, owner: UUID, finder: UUID) -> Handover | None:
        """Start with the next slot after the configured lead time."""
        after = self.clock() + timedelta(minutes=self.settings.pickup_lead_minutes)
        interval = self.settings.pickup_slot_minutes * 60
        first = datetime.fromtimestamp(ceil(after.timestamp() / interval) * interval, tz=UTC)
        return self.store.schedule(match, owner, finder, first, self.settings)

    def issue(self, handover: Handover) -> tuple[str, datetime] | None:
        """Reveal a fresh code once and persist only its digest and expiry."""
        code = f"{randbelow(1_000_000):06d}"
        expires = self.clock() + timedelta(minutes=self.settings.handover_otp_minutes)
        if self.store.issue(handover.id, self._hash(handover.id, code), expires):
            return code, expires
        return None

    def confirm(self, handover: Handover, code: str) -> bool:
        """Redeem a valid code and mark the handover resolved."""
        return self.store.confirm(
            handover.id, self._hash(handover.id, code), self.clock(), self.settings.handover_otp_attempts,
        )

    def _hash(self, handover_id: UUID, code: str) -> str:
        """Bind a code to this handover so hashes cannot be reused."""
        return digest(self._key, f"{handover_id}:{code}".encode(), "sha256").hex()


def calendar_url(handover: Handover) -> str:
    """Create a Google Calendar template using an explicit UTC time range."""
    dates = "/".join(
        date.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ") for date in (handover.starts_at, handover.ends_at)
    )
    query = urlencode({
        "action": "TEMPLATE", "text": "Lost & Found pickup", "dates": dates,
        "location": handover.pickup_point,
    })
    return f"https://calendar.google.com/calendar/render?{query}"
