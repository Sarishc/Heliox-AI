"""Resolve team context from API key or session cookie."""

from dataclasses import dataclass
from uuid import UUID

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.auth.cookie_auth import get_token_from_cookie_or_header
from app.auth.sessions import session_user
from app.core.db import get_db
from app.core.security import _get_team_api_key_by_value, get_request_id
from app.models.team_api_key import TeamAPIKey
from app.models.team_member import TeamMember


@dataclass
class TeamContext:
    """Team context from API key or session - has team_id for get_effective_team_id."""

    team_id: UUID


def _session_team(request: Request, db: Session) -> TeamContext | None:
    """The team of the request's live session, or None."""
    user = session_user(db, get_token_from_cookie_or_header(request))
    if user is None:
        return None
    membership = db.query(TeamMember).filter(TeamMember.user_id == user.id).first()
    return TeamContext(team_id=membership.team_id) if membership else None


async def verify_team_api_key_or_session(
    request: Request,
    db: Session = Depends(get_db),
) -> TeamAPIKey | TeamContext:
    """
    Verify team access from X-API-Key header OR from session cookie.
    Returns TeamAPIKey (when from API key) or TeamContext (when from session).
    Both have team_id attribute for get_effective_team_id.
    """
    api_key_value = request.headers.get("X-API-Key")

    # 1. Try API key first
    if api_key_value:
        try:
            api_key = _get_team_api_key_by_value(api_key_value, db, get_request_id())
            request.state.tenant_id = api_key.team_id
            return api_key
        except HTTPException as exc:
            if exc.status_code == status.HTTP_403_FORBIDDEN:
                raise  # valid key used outside its scope; say so instead of a vague 401
        except Exception:
            pass  # Fall through to session

    # 2. Try session cookie
    ctx = _session_team(request, db)
    if ctx:
        request.state.tenant_id = ctx.team_id
        return ctx

    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Missing X-API-Key header or valid session. Please login.",
        headers={"WWW-Authenticate": "ApiKey"},
    )


async def get_team_api_key_or_session_optional(
    request: Request,
    db: Session = Depends(get_db),
) -> TeamAPIKey | TeamContext | None:
    """
    Optional team resolution: X-API-Key or session.
    In dev, returns None when both missing. In prod/staging, raises 401.
    """
    from app.core.config import get_settings

    settings = get_settings()
    api_key_value = request.headers.get("X-API-Key")

    if api_key_value:
        try:
            return _get_team_api_key_by_value(api_key_value, db, get_request_id())
        except HTTPException as exc:
            if exc.status_code == status.HTTP_403_FORBIDDEN:
                raise  # valid key used outside its scope; say so instead of a vague 401
        except Exception:
            pass

    ctx = _session_team(request, db)
    if ctx:
        return ctx

    if settings.ENV in ("production", "staging"):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing X-API-Key header or valid session",
            headers={"WWW-Authenticate": "ApiKey"},
        )
    return None
