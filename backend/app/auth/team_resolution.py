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
    user_id: UUID | None = None  # the signed-in person


def select_session_team(db: Session, user, requested: str | None) -> UUID | None:
    """The team a signed-in user's request acts on.

    X-Team-Id picks one of the user's own teams (403 if the user is not a member of it). Without
    it, the team the user joined first, so a user in several teams always gets the same one.
    Returns None when the user belongs to no team. A session limited to one team (opened by that team's
    identity provider) acts on that team only: any other X-Team-Id is refused.
    """
    only_team = getattr(user, "session_team", None)
    if only_team is not None:
        if requested and requested != str(only_team):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="This session is for another team. Switch teams to open a session for it",
            )
        return only_team
    if requested:
        try:
            team_id = UUID(requested)
        except ValueError:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid X-Team-Id format")
        member = db.query(TeamMember).filter(TeamMember.user_id == user.id, TeamMember.team_id == team_id).first()
        if member is None:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="You are not a member of this team")
        return team_id
    first = (
        db.query(TeamMember)
        .filter(TeamMember.user_id == user.id)
        .order_by(TeamMember.created_at, TeamMember.id)
        .first()
    )
    return first.team_id if first else None


def _session_team(request: Request, db: Session) -> TeamContext | None:
    """The team of the request's live session, or None."""
    user = session_user(db, get_token_from_cookie_or_header(request))
    if user is None:
        return None
    team_id = select_session_team(db, user, request.headers.get("X-Team-Id"))
    return TeamContext(team_id=team_id, user_id=user.id) if team_id else None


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
