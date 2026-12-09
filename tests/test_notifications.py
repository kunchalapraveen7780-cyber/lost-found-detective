"""Exercise channel dispatch without making an SMTP connection."""

from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from pydantic import SecretStr

from app.agents.notification import Notification, SMTPChannel
from app.config import Settings


def test_optional_email_only_uses_configured_recipients(
    settings: Settings, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Skip absent config and send only the generic, fixed event message."""
    connect = MagicMock()
    monkeypatch.setattr("app.agents.notification.SMTP", connect)
    user = uuid4()
    notice = Notification(
        user_id=user, event="match_found", reference_id=uuid4(), message="A possible match is ready to review.",
    )
    assert not SMTPChannel(settings.model_copy(update={"smtp_recipients": {}})).deliver(notice)
    connect.assert_not_called()
    configured = settings.model_copy(update={
        "smtp_recipients": {user: "recipient@example.test"},
        "smtp_username": "sender@example.test", "smtp_password": SecretStr("smtp-test-secret"),
    })
    assert SMTPChannel(configured).deliver(notice)
    smtp = connect.return_value.__enter__.return_value
    smtp.starttls.assert_called_once()
    message = smtp.send_message.call_args.args[0]
    assert message["To"] == "recipient@example.test"
    assert message.get_content().strip() == notice.message
