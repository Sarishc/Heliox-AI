"""What waits until a person has confirmed their email address (HLX-032).

They can sign in and look around. Inviting people, creating API keys and connecting cloud accounts wait,
so that nobody can do those in the name of an address that isn't theirs. Where Heliox can't send email,
nobody could confirm, so nothing waits.
"""

from fastapi import Depends, HTTPException, status
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.auth.rbac import require_team_admin_or_api_key
from app.auth.team_resolution import TeamContext
from app.core.db import get_db
from app.models.oauth_identity import OAuthIdentity
from app.models.team_api_key import TeamAPIKey
from app.models.user import User
from app.services.email_notifications import is_email_configured

REFUSED = "Confirm your email address first: open the link in the email we sent you, or ask for a new one."


def must_confirm_email(db: Session, user: User) -> bool:
    if user.email_verified or not is_email_configured():
        return False
    # Google and the company's own sign-in (SAML) vouch for the address they give us
    vouched = db.query(OAuthIdentity.id).filter(
        OAuthIdentity.user_id == user.id,
        OAuthIdentity.email_verified.is_(True),
        func.lower(OAuthIdentity.email) == user.email.lower(),
    )
    return vouched.first() is None


def require_confirmed_email(db: Session, user: User) -> None:
    if must_confirm_email(db, user):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=REFUSED)


def require_confirmed_admin_or_api_key(
    auth_ctx: TeamAPIKey | TeamContext = Depends(require_team_admin_or_api_key),
    db: Session = Depends(get_db),
) -> TeamAPIKey | TeamContext:
    """Like require_team_admin_or_api_key, and a signed-in person must have confirmed their email."""
    if isinstance(auth_ctx, TeamContext):
        require_confirmed_email(db, db.query(User).filter(User.id == auth_ctx.user_id).one())
    return auth_ctx
