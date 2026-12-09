"""Return the body-size rejection as JSON whichever layer detects it."""

import json

from starlette.middleware.body_limit import RequestBodyLimitMiddleware
from starlette.types import ASGIApp, Message, Receive, Scope, Send


def photo_limit_message(max_image_bytes: int) -> str:
    """Describe the photo limit in the words the browser form also uses."""
    return f"Photo must be {max_image_bytes / (1024 * 1024):g} MB or smaller."


class JSONBodyLimitMiddleware:
    """Reject oversized bodies with a JSON 413 before or while reading them."""

    def __init__(self, app: ASGIApp, max_body_size: int, message: str) -> None:
        self.app = RequestBodyLimitMiddleware(app, max_body_size)
        self.max_body_size = max_body_size
        self.body = json.dumps({"detail": message}).encode()

    async def _reject(self, send: Send) -> None:
        await send({
            "type": "http.response.start", "status": 413,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(self.body)).encode()),
                (b"connection", b"close"),
            ],
        })
        await send({"type": "http.response.body", "body": self.body})

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        for name, value in scope["headers"]:
            if name == b"content-length" and value.isdigit() and int(value) > self.max_body_size:
                await self._reject(send)
                return

        replaced = False

        async def send_json(message: Message) -> None:
            nonlocal replaced
            if message["type"] == "http.response.start" and message["status"] == 413:
                # Starlette answers in plain text or with a generic JSON detail; use one message.
                replaced = True
                await self._reject(send)
                return
            if replaced:
                return
            await send(message)

        await self.app(scope, receive, send_json)
