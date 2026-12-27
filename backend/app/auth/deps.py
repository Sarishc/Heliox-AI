"""Authentication dependencies for FastAPI."""

from typing import Optional

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.orm import Session

from app.auth.cookie_auth import get_token_from_cookie_or_header
from app.auth.sessions import session_user
from app.core.db import get_db
from app.models.user import User

# OAuth2 scheme for token authentication (Authorization: Bearer header) - optional for cookie fallback
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="api/v1/auth/login", auto_error=False)
oauth2_scheme_optional = OAuth2PasswordBearer(tokenUrl="api/v1/auth/login", auto_error=False)


# These run on worker threads (plain def): they wait for Redis and the database, which would stop every
# other request if it happened on the event loop.
def get_current_user(
    request: Request,
    db: Session = Depends(get_db),
    header_token: Optional[str] = Depends(oauth2_scheme),
) -> User:
    """The signed-in user (cookie or Authorization header). 401 if there is no live session."""
    token = get_token_from_cookie_or_header(request) or header_token
    user = session_user(db, token)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Session expired. Please login again." if token else "Not authenticated",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return user


def get_current_user_optional(
    request: Request,
    db: Session = Depends(get_db),
    token: Optional[str] = Depends(oauth2_scheme_optional),
) -> Optional[User]:
    """The signed-in user, or None."""
    return session_user(db, get_token_from_cookie_or_header(request) or token)


async def get_current_active_user(
    current_user: User = Depends(get_current_user),
) -> User:
    """
    Get current active user.

    Args:
        current_user: Current authenticated user

    Returns:
        User instance

    Raises:
        HTTPException: 401 if the user is inactive
    """
    if not current_user.is_active:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Inactive user")
    return current_user
