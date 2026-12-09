"""Issue and authenticate opaque credentials without storing raw tokens."""

from hashlib import sha256
from secrets import token_urlsafe
from uuid import UUID, uuid4

from fastapi import HTTPException, Request

from app.db import ItemRepository
from app.models import Identity


def issue_identity(repository: ItemRepository) -> Identity:
    """Create a local demo account with a 256-bit bearer token."""
    identity = Identity(user_id=uuid4(), token=token_urlsafe(32))
    repository.save_identity(identity.user_id, sha256(identity.token.encode()).hexdigest())
    return identity


def authenticate(request: Request, *, optional: bool = False) -> UUID | None:
    """Verify a bearer token against its stored digest."""
    authorization = request.headers.get("Authorization")
    if authorization is None and optional:
        return None
    scheme, _, token = (authorization or "").partition(" ")
    if scheme.lower() == "bearer" and token.isascii() and len(token) == 43:
        user = request.app.state.repository.identity(sha256(token.encode()).hexdigest())
        if user is not None:
            return user
    raise HTTPException(401, "A valid account token is required.", headers={"WWW-Authenticate": "Bearer"})
