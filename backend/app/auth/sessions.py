"""
Signed-in sessions: the only place that opens, checks, extends or ends one.

A session is a signed token plus a Redis key. The token fixes who signed in and when, so nothing can move
the 12-hour limit. The key is the proof of recent activity: it expires after an hour without any, and
signing out deletes it. A session without its key is over, so losing Redis data signs people out and never
brings an ended session back.
"""

import hashlib
import hmac
import secrets
import time
from typing import Any, Callable, Optional
from uuid import UUID

import jwt
from fastapi import HTTPException, Response, status
from redis.exceptions import RedisError
from sqlalchemy.orm import Session

from app.auth.security import ALGORITHM, SECRET_KEY
from app.auth.session_scope import ONLY_TEAM_CLAIM, session_allowed
from app.core.cache import require_redis
from app.core.config import get_settings
from app.crud import user as crud_user
from app.models.user import User

IDLE_SECONDS = 60 * 60
MAX_SECONDS = 12 * 60 * 60

_KEY_PREFIX = "heliox:session:"


def _redis(command: Callable[[Any], Any]) -> Any:
    """Run one Redis command. 503 when Redis is down: a session is never assumed to be live, or to have ended."""
    client = require_redis()
    try:
        return command(client)
    except RedisError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Sessions are temporarily unavailable."
        ) from exc


def _password_mark(user: User) -> str:
    """Changes with the password, so a new password ends every session opened under the old one."""
    return hmac.new(SECRET_KEY.encode(), f"session:{user.hashed_password}".encode(), hashlib.sha256).hexdigest()[:32]


def open_session(user: User, only_team: Optional[UUID] = None) -> str:
    """Sign a user in and return the session token. `only_team` limits the session to that team."""
    claims = {
        "sub": user.email,
        "sid": secrets.token_urlsafe(24),
        "pwd": _password_mark(user),
        "exp": int(time.time()) + MAX_SECONDS,  # nothing issues a later one for this session
    }
    if only_team is not None:
        claims[ONLY_TEAM_CLAIM] = str(only_team)
    _redis(lambda r: r.setex(_KEY_PREFIX + claims["sid"], IDLE_SECONDS, "1"))
    return jwt.encode(claims, SECRET_KEY, algorithm=ALGORITHM)


def _read(token: Optional[str]) -> Optional[dict[str, Any]]:
    """The claims of a token this app signed that is under 12 hours old, or None."""
    if not token:
        return None
    try:
        return jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM], options={"require": ["exp", "sub", "sid", "pwd"]})
    except jwt.PyJWTError:
        return None


def live_claims(token: Optional[str]) -> Optional[dict[str, Any]]:
    """Claims of a session that was used in the last hour and not signed out, or None. Not proof of access:
    use session_user for that, which also checks the account."""
    claims = _read(token)
    if claims is None or not _redis(lambda r: r.exists(_KEY_PREFIX + claims["sid"])):
        return None
    return claims


def session_user(db: Session, token: Optional[str]) -> Optional[User]:
    """The active user a live session belongs to, or None. Never counts as activity."""
    claims = live_claims(token)
    if claims is None:
        return None
    user = crud_user.get_by_email(db, email=claims["sub"])
    if user is None or not user.is_active or not session_allowed(db, claims, user):
        return None
    return user if hmac.compare_digest(str(claims["pwd"]), _password_mark(user)) else None


def record_activity(db: Session, token: Optional[str]) -> bool:
    """Restart the idle hour. False if the session is already over: this never revives one."""
    claims = _read(token)
    if claims is None or session_user(db, token) is None:
        return False
    return bool(_redis(lambda r: r.expire(_KEY_PREFIX + claims["sid"], IDLE_SECONDS)))


def close_session(token: Optional[str]) -> None:
    """Sign out. Every copy of the token stops working."""
    claims = _read(token)
    if claims is not None:
        _redis(lambda r: r.delete(_KEY_PREFIX + claims["sid"]))


def set_session_cookie(response: Response, token: str) -> None:
    settings = get_settings()
    response.set_cookie(
        key=settings.AUTH_COOKIE_NAME,
        value=token,
        max_age=MAX_SECONDS,
        httponly=True,
        secure=settings.ENV in ("production", "staging"),
        samesite="lax",  # sent on top-level navigation, so links into the app and SSO redirects arrive signed in
        path="/",
    )
