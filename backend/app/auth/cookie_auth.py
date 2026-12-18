"""Where a request carries its session token."""

from typing import Optional

from fastapi import Request

from app.core.config import get_settings

settings = get_settings()


def get_token_from_cookie_or_header(request: Request) -> Optional[str]:
    """Extract JWT from cookie (preferred) or Authorization header."""
    cookie_name = settings.AUTH_COOKIE_NAME
    token = request.cookies.get(cookie_name)
    if token:
        return token

    auth_header = request.headers.get("Authorization")
    if auth_header and auth_header.startswith("Bearer "):
        return auth_header[7:].strip()

    return None
