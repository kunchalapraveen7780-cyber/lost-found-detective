"""Create in-app messages and optionally deliver them over Gmail SMTP."""

from contextlib import closing
from email.message import EmailMessage
from smtplib import SMTP, SMTPException
from ssl import create_default_context
from typing import Literal, Protocol
from uuid import UUID, uuid4

from pydantic import AwareDatetime, BaseModel, Field

from app.config import Settings
from app.db import SQLiteItemRepository
from app.models import utc_now

Event = Literal["match_found", "finder_match", "verification_passed", "handover_scheduled", "item_returned"]
MESSAGES: dict[Event, str] = {
    "finder_match": "Your found item has a possible match. The claimant can now verify ownership.",
    "match_found": "A possible match is ready to review.",
    "verification_passed": "Ownership was verified for a match.",
    "handover_scheduled": "A pickup time and location have been scheduled.",
    "item_returned": "The finder confirmed the item was returned.",
}


class Notification(BaseModel):
    """A safe workflow message for one account."""

    id: UUID = Field(default_factory=uuid4)
    user_id: UUID
    event: Event
    reference_id: UUID
    message: str
    created_at: AwareDatetime = Field(default_factory=utc_now)


class NotificationChannel(Protocol):
    """Deliver a notification to a configured destination."""

    def deliver(self, notification: Notification) -> bool:
        """Return true if a new delivery was recorded or sent."""
        ...


class InAppChannel:
    """Persist deduplicated notifications for the authenticated inbox."""

    def __init__(self, repository: SQLiteItemRepository) -> None:
        self.repository = repository
        with closing(repository.connect()) as connection, connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS notifications (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES identities(user_id),
                    event TEXT NOT NULL,
                    reference_id TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    record_json TEXT NOT NULL,
                    UNIQUE (user_id, event, reference_id)
                );
                CREATE INDEX IF NOT EXISTS notification_inbox ON notifications(user_id, created_at DESC);
                """
            )

    def deliver(self, notification: Notification) -> bool:
        """Record an event once per recipient."""
        with closing(self.repository.connect()) as connection, connection:
            cursor = connection.execute(
                """INSERT INTO notifications (id, user_id, event, reference_id, created_at, record_json)
                VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT DO NOTHING""",
                (
                    str(notification.id), str(notification.user_id), notification.event,
                    str(notification.reference_id), notification.created_at.isoformat(),
                    notification.model_dump_json(),
                ),
            )
            return cursor.rowcount == 1

    def inbox(self, user: UUID, limit: int) -> list[Notification]:
        """Read the latest messages for a single account."""
        with closing(self.repository.connect()) as connection:
            rows = connection.execute(
                """SELECT record_json FROM notifications WHERE user_id = ?
                ORDER BY created_at DESC, id DESC LIMIT ?""",
                (str(user), limit),
            )
            return [Notification.model_validate_json(row["record_json"]) for row in rows]


class SMTPChannel:
    """Send generic messages to administrator-approved addresses over TLS."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def deliver(self, notification: Notification) -> bool:
        """Skip unconfigured recipients and preserve the inbox on email failure."""
        settings = self.settings
        recipient = settings.smtp_recipients.get(notification.user_id)
        if not recipient or not settings.smtp_username or not settings.smtp_password:
            return False
        password = settings.smtp_password.get_secret_value()
        if not password:
            return False
        message = EmailMessage()
        message["Subject"] = "Lost & Found Detective update"
        message["From"] = settings.smtp_username
        message["To"] = recipient
        message.set_content(notification.message)
        try:
            with SMTP(settings.smtp_host, settings.smtp_port, timeout=5) as smtp:
                smtp.starttls(context=create_default_context())
                smtp.login(settings.smtp_username, password)
                smtp.send_message(message)
        except (OSError, SMTPException):
            return False
        return True


class NotificationAgent:
    """Write the inbox first and optionally mirror newly recorded messages."""

    def __init__(self, inbox: InAppChannel, email: NotificationChannel) -> None:
        self.inbox = inbox
        self.email = email

    def notify(self, event: Event, reference_id: UUID, recipients: set[UUID]) -> None:
        """Send a fixed, evidence-free message to each participant."""
        for user in recipients:
            notification = Notification(
                user_id=user, event=event, reference_id=reference_id, message=MESSAGES[event]
            )
            if self.inbox.deliver(notification):
                self.email.deliver(notification)
