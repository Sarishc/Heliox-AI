"""OAuth authentication API routes."""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import Optional
from urllib.parse import urlencode, urlparse
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.db import get_db
from app.core.security import create_access_token
from app.auth.security import ACCESS_TOKEN_EXPIRE_MINUTES
from app.models.team import Team
from app.auth.oauth_google import (
    GOOGLE_TX_COOKIE,
    GOOGLE_TX_COOKIE_PATH,
    STATE_TTL_SECONDS,
    GoogleSignInRefused,
    new_browser_binding,
    tx_cookie_name,
    tx_cookie_path,
    tx_cookie_secure,
    authorize_google_sign_in,
    build_google_auth_url,
    validate_and_pop_state,
    exchange_code_for_token,
    get_google_userinfo,
    check_domain_allowed,
    record_google_sign_in,
)

router = APIRouter()
logger = logging.getLogger(__name__)
settings = get_settings()

GOOGLE_CALLBACK_PATH = "/api/v1/auth/google/callback"


class RedactGoogleCallbackQuery(logging.Filter):
    """Keep the code and state of Google callbacks out of the access log: only the path is written."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple) and any(isinstance(arg, str) for arg in record.args):
            record.args = tuple(_redact_callback_query(arg) for arg in record.args)
        return True


def _redact_callback_query(value: object) -> object:
    if isinstance(value, str) and "?" in value and value.partition("?")[0].rstrip("/") == GOOGLE_CALLBACK_PATH:
        return f"{GOOGLE_CALLBACK_PATH}?[redacted]"
    return value


_access_logger = logging.getLogger("uvicorn.access")
if not any(isinstance(existing, RedactGoogleCallbackQuery) for existing in _access_logger.filters):
    _access_logger.addFilter(RedactGoogleCallbackQuery())


# Pydantic schemas
class OAuthStartRequest(BaseModel):
    """Request to start OAuth flow."""

    team_id: str = Field(description="Team ID for SSO")
    redirect_uri: Optional[str] = Field(
        default=None,
        description="Frontend redirect URI after OAuth (default: frontend URL)",
    )


class OAuthCallbackResponse(BaseModel):
    """OAuth callback response with token."""

    access_token: str
    token_type: str = "bearer"
    user_id: str
    team_id: str
    email: str


@router.post("/google/start")
async def google_oauth_start(
    *,
    db: Session = Depends(get_db),
    request_data: OAuthStartRequest,
    response: Response,
):
    """
    Start Google OAuth flow.

    Flow:
    1. Validate team exists and SSO is enabled
    2. Generate state and nonce
    3. Build Google OAuth URL
    4. Return redirect URL
    """
    # Validate Google OAuth is configured
    if not settings.GOOGLE_CLIENT_ID or not settings.GOOGLE_CLIENT_SECRET:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Google SSO is not configured. Set GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET in the backend environment. See backend/.env.example for setup.",
        )
    # Validate team
    team = db.query(Team).filter(Team.id == request_data.team_id).first()

    if not team:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Team not found")

    if not team.sso_enabled:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="SSO is not enabled for this team",
        )

    # request_data.redirect_uri is accepted for compatibility but never used: the
    # callback always returns to the configured FRONTEND_URL
    binding = new_browser_binding()
    auth_url, state = build_google_auth_url(
        team_id=str(team.id),
        redirect_uri=settings.GOOGLE_REDIRECT_URI,
        binding=binding,
    )
    # Only this browser can complete the sign-in. Lax, because Google's redirect
    # back is a cross-site top-level navigation. Over HTTPS it is a __Host- cookie
    # (Secure, Path=/, no Domain); in plain-HTTP development it is scoped to the
    # Google auth routes. See oauth_google.tx_cookie_name.
    response.set_cookie(
        key=tx_cookie_name(),
        value=binding,
        max_age=STATE_TTL_SECONDS,
        httponly=True,
        secure=tx_cookie_secure(),
        samesite="lax",
        path=tx_cookie_path(),
    )

    logger.info(f"Started Google OAuth flow for team {team.id}")

    return {"auth_url": auth_url, "state": state}


@router.get("/google/callback")
async def google_oauth_callback(
    request: Request,
    code: Optional[str] = Query(None, description="Authorization code from Google"),
    state: Optional[str] = Query(None, description="OAuth state token"),
    error: Optional[str] = Query(None, description="OAuth error code from Google, e.g. access_denied"),
    db: Session = Depends(get_db),
):
    """
    Handle Google OAuth callback.

    Flow:
    1. Validate state (consumed once, and only for the browser that started sign-in)
    2. If Google returned an error (e.g. the user cancelled): back to /login, no session
    3. Exchange code for token
    4. Get user info from Google
    5. Check domain allowlist
    6. Check the established identity binding and team membership
    7. Issue JWT token
    8. Redirect to frontend

    Every outcome clears the transaction cookie. Rejections before the state is
    accepted return an error status; later ones return to /login with a fixed code.
    """
    # Consume the state, and only for the browser that started this sign-in. A
    # provider error is trusted only after this check, like an authorization code.
    try:
        state_data = validate_and_pop_state(state or "", request.cookies.get(tx_cookie_name()))
    except HTTPException as unavailable:  # Redis unavailable: fail closed
        return _callback_refused(unavailable.status_code, unavailable.detail)

    if not state_data:
        return _callback_refused(status.HTTP_400_BAD_REQUEST, "Invalid or expired OAuth state")

    if error is not None:
        # Only a known error code is logged; error_description and error_uri are never read
        reason = error if error in _GOOGLE_OAUTH_ERRORS else "unrecognized"
        logger.info("Google returned an OAuth error: %s", reason)
        return _login_error(_frontend_origin(), "oauth_cancelled" if reason == "access_denied" else "oauth_failed")

    if not code:
        logger.warning("Google OAuth callback rejected: no authorization code")
        return _login_error(_frontend_origin(), "oauth_failed")

    try:
        team_id = UUID(str(state_data["team_id"]))
    except (KeyError, TypeError, ValueError):
        return _callback_refused(status.HTTP_400_BAD_REQUEST, "Invalid OAuth team binding")
    redirect_uri = settings.GOOGLE_REDIRECT_URI
    frontend = _frontend_origin()

    # Get team
    team = db.query(Team).filter(Team.id == team_id).first()

    if not team:
        return _callback_refused(status.HTTP_404_NOT_FOUND, "Team not found")

    try:
        # Exchange code for token
        token_response = await exchange_code_for_token(code, redirect_uri)
        access_token = token_response.get("access_token")
        refresh_token = token_response.get("refresh_token")
        expires_in = token_response.get("expires_in")

        if not access_token:
            raise Exception("No access token in response")

        # Get user info
        userinfo = await get_google_userinfo(access_token)

        email = userinfo.get("email")
        provider_user_id = userinfo.get("id")
        name = userinfo.get("name")
        picture = userinfo.get("picture")

        if not email or not provider_user_id:
            raise Exception("Missing required user info from Google")

        # Check domain allowlist
        if not check_domain_allowed(email, team):
            logger.warning(f"OAuth login blocked for {email} - domain not allowed for team {team.id}")
            return _login_error(frontend, "domain_not_allowed")

        # An established binding into this team, for an active single-team member, or nothing
        user, identity = authorize_google_sign_in(
            db,
            team_id=team_id,
            provider_user_id=str(provider_user_id),
            email_verified=userinfo.get("verified_email"),
        )
        record_google_sign_in(
            identity,
            email=email,
            name=name,
            picture=picture,
            access_token=access_token,
            refresh_token=refresh_token,
            expires_in=expires_in,
        )
        db.commit()

        # Create session JWT (sub=email for consistency with cookie auth)
        session_token = create_access_token(
            data={"sub": user.email},
            expires_delta=timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES),
        )

        logger.info(f"Google OAuth successful for user {user.id}, team {team.id}")

        # Set httpOnly cookie and redirect to dashboard (no token in URL)
        response = RedirectResponse(url=f"{frontend}/", status_code=302)
        secure = settings.ENV in ("production", "staging")
        response.set_cookie(
            key=settings.AUTH_COOKIE_NAME,
            value=session_token,
            max_age=settings.AUTH_COOKIE_MAX_AGE,
            httponly=True,
            secure=secure,
            samesite="strict",
            path="/",
        )
        _clear_tx_cookie(response)
        return response

    except GoogleSignInRefused as refused:
        db.rollback()
        logger.warning("Google sign-in refused (%s): %s", refused.code, refused)
        return _login_error(frontend, refused.code)
    except Exception:
        db.rollback()
        logger.error("Google OAuth callback failed", exc_info=True)
        # A fixed code only: exception text must never reach the URL or the page
        return _login_error(frontend, "oauth_failed")


_LOGIN_ERROR_CODES = frozenset(
    {
        "oauth_failed",
        "oauth_cancelled",
        "domain_not_allowed",
        "email_not_verified",
        "sso_account_not_linked",
        "sso_team_access_denied",
        "sso_multi_team_unsupported",
        "sso_identity_conflict",
        "account_disabled",
    }
)


def _frontend_origin() -> str:
    """
    Where every Google callback returns: the origin of the configured FRONTEND_URL,
    rebuilt from its parts. Nothing from the request or the OAuth state is used.
    """
    configured = urlparse(settings.FRONTEND_URL or "http://localhost:3000")
    if configured.scheme not in ("http", "https") or not configured.hostname:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Google SSO is misconfigured.",
        )
    port = f":{configured.port}" if configured.port else ""
    return f"{configured.scheme}://{configured.hostname}{port}"


def _login_error(frontend: str, code: str) -> RedirectResponse:
    safe_code = code if code in _LOGIN_ERROR_CODES else "oauth_failed"
    response = RedirectResponse(url=f"{frontend}/login?{urlencode({'error': safe_code})}", status_code=302)
    _clear_tx_cookie(response)
    return response


# Error codes Google's authorization endpoint may return (RFC 6749 4.1.2.1 and
# Google's OAuth 2.0 documentation). Anything else is logged as "unrecognized".
# (One string, so apps/app/tests/sso-errors.test.mjs reads only the /login codes above.)
_GOOGLE_OAUTH_ERRORS = frozenset(
    "access_denied invalid_request unauthorized_client unsupported_response_type invalid_scope "
    "server_error temporarily_unavailable admin_policy_enforced disallowed_useragent org_internal "
    "invalid_client redirect_uri_mismatch interaction_required login_required consent_required "
    "account_selection_required".split()
)


def _callback_refused(status_code: int, detail: object) -> JSONResponse:
    """A callback rejected before its state was accepted: same status and body as before, and the cookie is dropped."""
    response = JSONResponse(status_code=status_code, content={"detail": detail})
    _clear_tx_cookie(response)
    return response


def _clear_tx_cookie(response: Response) -> None:
    """
    The transaction is spent once the callback has run: drop its cookie, with the
    name, path and flags it was set with. Over HTTPS, a cookie from before the
    __Host- name is dropped too; it is never read.
    """
    response.delete_cookie(
        key=tx_cookie_name(),
        path=tx_cookie_path(),
        secure=tx_cookie_secure(),
        httponly=True,
        samesite="lax",
    )
    if tx_cookie_name() != GOOGLE_TX_COOKIE:
        response.delete_cookie(
            key=GOOGLE_TX_COOKIE,
            path=GOOGLE_TX_COOKIE_PATH,
            secure=True,
            httponly=True,
            samesite="lax",
        )


@router.get("/google/test")
async def test_google_oauth_config():
    """
    Test Google OAuth configuration.

    Returns configuration status (without exposing secrets).
    """
    config_status = {
        "client_id_configured": bool(settings.GOOGLE_CLIENT_ID),
        "client_secret_configured": bool(settings.GOOGLE_CLIENT_SECRET),
        "redirect_uri": settings.GOOGLE_REDIRECT_URI,
        "frontend_url": (settings.FRONTEND_URL if hasattr(settings, "FRONTEND_URL") else None),
    }

    return config_status
