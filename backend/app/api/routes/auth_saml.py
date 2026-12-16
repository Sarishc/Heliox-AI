"""SAML 2.0 authentication routes for Okta and other IdPs."""

import logging
from urllib.parse import urlencode
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.db import get_db
from app.models.team import Team
from app.models.team_saml_config import TeamSamlConfig
from app.auth.saml import (
    SAML_TX_COOKIE,
    STATE_TTL_SECONDS,
    init_saml_login,
    process_saml_response,
    get_sp_metadata,
)

router = APIRouter()
logger = logging.getLogger(__name__)
settings = get_settings()

# Real responses are a few KB; certificates and many group attributes can make them larger
MAX_ACS_BYTES = 512 * 1024


class SamlLoginRequest(BaseModel):
    """Request to initiate SAML login."""

    team_id: str = Field(description="Team ID for SSO")
    redirect_uri: Optional[str] = Field(default=None, description="Frontend redirect after login")


def _remember_browser(response: Response, binding: str) -> None:
    """Ties the sign-in to this browser; the IdP's answer is refused in any other."""
    response.set_cookie(
        SAML_TX_COOKIE, binding, max_age=STATE_TTL_SECONDS, httponly=True, secure=True, samesite="none", path="/"
    )


def _forget_browser(response: Response) -> None:
    response.delete_cookie(SAML_TX_COOKIE, path="/", secure=True, httponly=True, samesite="none")


@router.post("/login")
async def saml_login_start(
    request_data: SamlLoginRequest,
    response: Response,
    db: Session = Depends(get_db),
):
    """
    Initiate SAML login flow.
    Returns redirect URL to IdP. Frontend redirects user there.
    """
    try:
        redirect_url, state, binding = init_saml_login(db=db, team_id=request_data.team_id)
        _remember_browser(response, binding)
        return {"auth_url": redirect_url, "state": state}
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e),
        )


@router.get("/login")
async def saml_login_start_get(
    team_id: str = Query(..., description="Team ID"),
    db: Session = Depends(get_db),
):
    """
    Initiate SAML login via GET (for IdP-initiated or direct links).
    Redirects to IdP.
    """
    try:
        redirect_url, _, binding = init_saml_login(db=db, team_id=team_id)
        response = RedirectResponse(url=redirect_url, status_code=302)
        _remember_browser(response, binding)
        return response
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(e),
        )


@router.post("/acs", response_class=HTMLResponse)
async def saml_acs(
    request: Request,
    db: Session = Depends(get_db),
):
    """
    SAML Assertion Consumer Service.
    Receives POST from IdP with SAMLResponse and RelayState.
    Validates assertion, creates session, redirects to dashboard.
    """
    size = request.headers.get("content-length", "")
    if not size.isdigit() or int(size) > MAX_ACS_BYTES:
        return _redirect_to_login_error("response_too_large")
    form = await request.form()
    saml_response = form.get("SAMLResponse")
    relay_state = form.get("RelayState", "")

    if not saml_response:
        logger.warning("SAML ACS called without SAMLResponse")
        return _redirect_to_login_error("missing_response")

    try:
        user, team_id, session_token = process_saml_response(
            db=db,
            saml_response=saml_response,
            relay_state=relay_state,
            binding=request.cookies.get(SAML_TX_COOKIE),
        )
    except ValueError as e:
        logger.warning("SAML ACS validation failed: %r", e)
        return _redirect_to_login_error(str(e))
    except HTTPException as e:  # Redis is down: nothing is accepted, and the person is back at the login page
        logger.error("SAML ACS unavailable: %s", e.detail)
        return _redirect_to_login_error("temporarily_unavailable")

    frontend_url = settings.FRONTEND_URL or "http://localhost:3000"
    dashboard_url = f"{frontend_url.rstrip('/')}/"

    response = RedirectResponse(url=dashboard_url, status_code=302)
    secure = settings.ENV in ("production", "staging")
    response.set_cookie(
        key=settings.AUTH_COOKIE_NAME,
        value=session_token,
        max_age=settings.AUTH_COOKIE_MAX_AGE,
        httponly=True,
        secure=secure,
        samesite="lax",  # as at password login; Google's redirect back must carry the session to link
        path="/",
    )
    _forget_browser(response)
    return response


def _redirect_to_login_error(message: str) -> RedirectResponse:
    """Redirect to login page with error."""
    frontend_url = settings.FRONTEND_URL or "http://localhost:3000"
    # Encoded and sent as a redirect: the message can quote the IdP's response, so it must not reach HTML or script
    query = urlencode({"error": "saml_failed", "message": message})
    response = RedirectResponse(url=f"{frontend_url.rstrip('/')}/login?{query}", status_code=303)
    _forget_browser(response)
    return response


@router.get("/metadata")
async def saml_metadata(
    team_id: UUID = Query(..., description="Team ID"),
    db: Session = Depends(get_db),
):
    """
    Return SP metadata XML for IdP configuration.
    Team admins use this when setting up Okta/IdP.
    """
    team = db.query(Team).filter(Team.id == team_id).first()
    if not team:
        raise HTTPException(status_code=404, detail="Team not found")

    saml_config = (
        db.query(TeamSamlConfig)
        .filter(
            TeamSamlConfig.team_id == team_id,
            TeamSamlConfig.enabled == True,
        )
        .first()
    )
    if not saml_config:
        raise HTTPException(
            status_code=404,
            detail="SAML is not configured for this team",
        )

    try:
        metadata_xml = get_sp_metadata(str(team_id), saml_config)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    return Response(content=metadata_xml, media_type="application/xml")
