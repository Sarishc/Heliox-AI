"""Authentication endpoints with httpOnly cookie support."""

import asyncio
import logging
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    HTTPException,
    Request,
    Response,
    status,
)
from fastapi.security import OAuth2PasswordRequestForm
from pydantic import BaseModel, EmailStr, field_validator
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth.cookie_auth import get_token_from_cookie_or_header
from app.auth.sessions import (
    close_session,
    open_session,
    record_activity,
    session_user,
    set_session_cookie,
    switch_session,
    switchable_teams,
)
from app.models.team import Team
from app.models.team_member import TeamMember, TeamRole
from app.auth.brute_force import (
    check_login_rate_limit,
    record_login_attempt,
    is_locked_out,
    is_captcha_required,
    verify_login_captcha,
)
from app.core.client_ip import get_client_address
from app.core.config import get_settings
from app.core.db import get_db
from app.crud import user as crud_user
from app.schemas.user import UserCreate
from app.services.team_data import deleted_teams_of

logger = logging.getLogger(__name__)

router = APIRouter()
settings = get_settings()


def _clear_auth_cookie(response: Response) -> None:
    """Clear the auth cookie."""
    response.delete_cookie(
        key=settings.AUTH_COOKIE_NAME,
        path="/",
        httponly=True,
        samesite="lax",
    )


@router.post(
    "/register",
    status_code=status.HTTP_201_CREATED,
    summary="Register a new user account",
)
def register(
    *,
    db: Session = Depends(get_db),
    background_tasks: BackgroundTasks,
    user_in: UserCreate,
) -> Any:
    """
    Register a new user.
    Auto-creates a default team and adds the user as owner so they can use the dashboard.
    Sends an email verification link in the background when email is configured.
    Returns email_configured=false in response when RESEND_API_KEY is not set so the
    frontend can display an inline notice to the user.
    """
    from app.services.email_notifications import (
        email_delivery_mode,
        send_email_verification,
        is_email_configured,
    )

    existing_user = crud_user.get_by_email(db, email=user_in.email)
    if existing_user:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Email already registered")
    try:
        user = crud_user.create(db, obj_in=user_in)
    except IntegrityError:  # the same sign-up sent twice: the other request created the account first
        db.rollback()
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Email already registered")
    # Create default team and add user as owner (required for dashboard access)
    base = (user_in.full_name or user_in.email.split("@")[0]).strip() or "My"
    team = Team(name=f"{base}'s Team")  # names are per owner (HLX-054): no check against other customers
    db.add(team)
    db.flush()
    membership = TeamMember(
        team_id=team.id,
        user_id=user.id,
        role=TeamRole.OWNER,
    )
    db.add(membership)

    # Generate email verification token
    raw_token = crud_user.create_email_verification_token(db, user=user)
    db.commit()
    db.refresh(user)

    email_configured = is_email_configured()

    if email_configured:
        # Send verification email asynchronously (non-blocking)
        frontend_url = settings.FRONTEND_URL.rstrip("/")
        verify_url = f"{frontend_url}/verify-email?token={raw_token}"
        background_tasks.add_task(
            asyncio.run,
            send_email_verification(to_email=user.email, verify_url=verify_url),
        )
        logger.info(f"Registered user {user.id}, verification email queued")
    else:
        logger.warning(
            f"Registered user {user.id} but RESEND_API_KEY is not configured; " "verification email was NOT sent"
        )

    # Return user dict with extra email_configured flag so frontend can show notice
    user_dict = {
        "id": str(user.id),
        "email": user.email,
        "full_name": user.full_name,
        "is_active": user.is_active,
        "email_verified": user.email_verified,
        "created_at": user.created_at.isoformat() if user.created_at else None,
        "email_configured": email_configured,
        # "dev_outbox": written to EMAIL_DEV_OUTBOX_DIR on the server, not sent
        "email_delivery": email_delivery_mode(),
    }
    return user_dict


@router.post("/login", summary="Authenticate and receive session cookie")
def login(
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
    form_data: OAuth2PasswordRequestForm = Depends(),
) -> Any:
    """
    Login with email/password. OWASP: per-account and per-client rate limits,
    lockout after 5 failures on the account, CAPTCHA after 3. Sets httpOnly cookie with JWT.
    """
    client = get_client_address(request)
    email = form_data.username

    # Rate limits: this account from this client, this account overall, this client overall
    limited, retry_after = check_login_rate_limit(client, email)
    if limited:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Too many login attempts. Try again in {retry_after} seconds.",
            headers={"Retry-After": str(retry_after)},
        )

    # Lockout after repeated failures; blocks the correct password too
    locked, remaining = is_locked_out(client, email)
    if locked:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Account temporarily locked. Try again in {remaining} seconds.",
            headers={"Retry-After": str(remaining)},
        )

    # CAPTCHA required after 3 failures
    captcha_needed = is_captcha_required(client, email)
    captcha_token = request.headers.get("X-Captcha-Token")
    if captcha_needed:
        if not captcha_token or not verify_login_captcha(client, captcha_token):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="CAPTCHA required. Please complete the CAPTCHA and resubmit.",
            )

    user = crud_user.authenticate(db, email=email, password=form_data.password)
    if not user:
        locked_out, captcha_required, lockout_sec = record_login_attempt(client, email, success=False)
        if locked_out:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"Too many failed attempts. Account locked for {lockout_sec // 60} minutes.",
                headers={"Retry-After": str(lockout_sec)},
            )
        detail = {"message": "Incorrect email or password"}
        if captcha_required:
            detail["captcha_required"] = True
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=detail,
        )
    if not crud_user.is_active(user):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Inactive user")

    record_login_attempt(client, email, success=True)

    # Ensure user has a team (fixes users who registered before auto-team was added)
    membership = db.query(TeamMember).filter(TeamMember.user_id == user.id).first()
    if not membership and not deleted_teams_of(db, user.id):  # HLX-108: they may want their deleted team back
        base = (user.full_name or user.email.split("@")[0] or "My").strip()
        team = Team(name=f"{base}'s Team")
        db.add(team)
        db.flush()
        db.add(TeamMember(team_id=team.id, user_id=user.id, role=TeamRole.OWNER))
        db.commit()

    set_session_cookie(response, open_session(user))
    return {
        "user": {
            "id": str(user.id),
            "email": user.email,
            "full_name": user.full_name,
        },
        "message": "Login successful",
    }


class SetSessionRequest(BaseModel):
    """Request body for set-session endpoint."""

    token: str
    redirect: str = "/"


@router.post("/set-session", summary="Set session from OAuth token")
def set_session(
    body: SetSessionRequest,
    response: Response,
    db: Session = Depends(get_db),
) -> Any:
    """
    Put a session token in the httpOnly cookie. It is the same session: its limits, its team and its
    sign-out do not change.
    """
    if session_user(db, body.token) is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or expired token")
    set_session_cookie(response, body.token)
    return {"redirect": body.redirect or "/", "message": "Session established"}


class SwitchTeamRequest(BaseModel):
    team_id: UUID


class SwitchableTeam(BaseModel):
    id: UUID
    name: str
    needs_own_sign_in: bool


@router.get(
    "/switchable-teams",
    response_model=list[SwitchableTeam],
    summary="Your other teams, when this session reaches one team only",
)
def list_switchable_teams(request: Request, db: Session = Depends(get_db)) -> Any:
    """Names only: reading anything else of these teams takes POST /switch-team, or their own sign-in."""
    user = session_user(db, get_token_from_cookie_or_header(request))
    if user is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Session expired. Please login again.")
    return switchable_teams(db, user)


@router.post("/switch-team", summary="Open a new session for another of your teams")
def switch_team(
    body: SwitchTeamRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
) -> Any:
    """
    A session opened through a team's identity provider reaches that team only. This ends it and opens a
    new one for another team the person belongs to, unless that team needs its own identity provider.
    """
    set_session_cookie(response, switch_session(db, get_token_from_cookie_or_header(request), body.team_id))
    return {"team_id": str(body.team_id), "message": "Session switched"}


@router.post("/logout", summary="Invalidate session and clear auth cookie")
def logout(
    request: Request,
    response: Response,
) -> Any:
    """End the session everywhere and clear its cookie."""
    close_session(get_token_from_cookie_or_header(request))
    _clear_auth_cookie(response)
    return {"message": "Logged out successfully"}


@router.post(
    "/activity",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Keep the session signed in",
)
def activity(request: Request, db: Session = Depends(get_db)) -> None:
    """
    Restart the hour after which an idle session ends. The web app calls this when the person clicks, types
    or scrolls. No other request counts, so polling and the event stream cannot keep an unattended tab
    signed in. It does not move the 12-hour limit.
    """
    if not record_activity(db, get_token_from_cookie_or_header(request)):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Session expired. Please login again.")


# ---------------------------------------------------------------------------
# Password reset
# ---------------------------------------------------------------------------


class ForgotPasswordRequest(BaseModel):
    email: EmailStr


class ResetPasswordRequest(BaseModel):
    token: str
    new_password: str

    @field_validator("new_password")
    @classmethod
    def password_strength(cls, v: str) -> str:
        if len(v) < 8:
            raise ValueError("Password must be at least 8 characters")
        return v


@router.post(
    "/forgot-password",
    status_code=status.HTTP_202_ACCEPTED,
    summary="Request password reset email",
)
def forgot_password(
    body: ForgotPasswordRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
) -> Any:
    """
    Request a password reset email.
    Always returns 202 regardless of whether the email exists (prevents enumeration).
    Returns 503 if email delivery is not configured — the user must know so they
    can contact support rather than waiting for an email that will never arrive.
    """
    from app.services.email_notifications import (
        send_password_reset_email,
        is_email_configured,
    )

    if not is_email_configured():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=("Email delivery is not configured. " "Contact support to reset your password."),
        )

    user = crud_user.get_by_email(db, email=body.email)
    if user and user.is_active:
        raw_token = crud_user.create_password_reset_token(db, user=user)
        frontend_url = settings.FRONTEND_URL.rstrip("/")
        reset_url = f"{frontend_url}/reset-password?token={raw_token}"
        background_tasks.add_task(
            asyncio.run,
            send_password_reset_email(
                to_email=user.email,
                reset_url=reset_url,
                expires_minutes=60,
            ),
        )
        logger.info(f"Password reset email queued for user {user.id}")
    else:
        # Constant-time response to prevent email enumeration
        logger.info(f"Password reset requested for unknown/inactive email: {body.email}")

    return {"message": "If that email is registered you will receive a reset link shortly"}


@router.post("/reset-password", summary="Reset password using email token")
def reset_password(
    body: ResetPasswordRequest,
    db: Session = Depends(get_db),
) -> Any:
    """
    Consume a password reset token and set a new password.
    Token is single-use and expires after 60 minutes. Every session opened with the old password ends.
    """
    user = crud_user.get_by_password_reset_token(db, raw_token=body.token)
    if not user:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or expired reset token",
        )

    # Check expiry
    expires_at = user.password_reset_token_expires_at
    if expires_at is not None and expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)  # SQLite returns timestamptz values naive (UTC)
    if expires_at is None or datetime.now(timezone.utc) > expires_at:
        # Wipe the stale token
        user.password_reset_token = None
        user.password_reset_token_expires_at = None
        db.add(user)
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Reset token has expired. Please request a new one.",
        )

    crud_user.reset_password(db, user=user, new_password=body.new_password)
    logger.info(f"Password reset completed for user {user.id}")
    return {"message": "Password updated successfully. Please log in with your new password."}


# ---------------------------------------------------------------------------
# Email verification
# ---------------------------------------------------------------------------


class ResendVerificationRequest(BaseModel):
    email: EmailStr


@router.get("/verify-email", summary="Verify email address from link")
def verify_email(
    token: str,
    db: Session = Depends(get_db),
) -> Any:
    """
    Verify a user's email address using the token from the verification email.
    Safe to call multiple times (idempotent if already verified).
    """
    user = crud_user.get_by_email_verification_token(db, raw_token=token)
    if not user:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or already-used verification token",
        )
    crud_user.mark_email_verified(db, user=user)
    logger.info(f"Email verified for user {user.id}")
    return {"message": "Email verified successfully. You can now log in."}


@router.post(
    "/resend-verification",
    status_code=status.HTTP_202_ACCEPTED,
    summary="Resend email verification link",
)
def resend_verification(
    body: ResendVerificationRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
) -> Any:
    """
    Re-send the email verification link.
    Returns 503 if email delivery is not configured — otherwise returns 202 to
    prevent email enumeration.
    """
    from app.services.email_notifications import (
        send_email_verification,
        is_email_configured,
    )

    if not is_email_configured():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=("Email delivery is not configured. " "Contact support to verify your email address."),
        )

    user = crud_user.get_by_email(db, email=body.email)
    if user and user.is_active and not user.email_verified:
        raw_token = crud_user.create_email_verification_token(db, user=user)
        frontend_url = settings.FRONTEND_URL.rstrip("/")
        verify_url = f"{frontend_url}/verify-email?token={raw_token}"
        background_tasks.add_task(
            asyncio.run,
            send_email_verification(to_email=user.email, verify_url=verify_url),
        )
        logger.info(f"Verification email re-queued for user {user.id}")

    return {"message": "If that address is registered and unverified, a new link has been sent"}
