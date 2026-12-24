"""\"Report a problem\": a signed-in person's message goes to the support inbox with its context (HLX-115)."""

import asyncio
import html
import logging
from typing import Any, cast

from fastapi import APIRouter, Depends, Header, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.auth.deps import get_current_active_user
from app.auth.team_resolution import select_session_team
from app.core.cache import require_redis
from app.core.config import get_settings
from app.core.db import get_db
from app.core.logging import get_request_id
from app.models.team import Team
from app.models.user import User
from app.services.email_notifications import is_email_configured, send_email_alert

router = APIRouter()
logger = logging.getLogger(__name__)

REPORTS_PER_HOUR = 5


class ProblemReport(BaseModel):
    message: str = Field(..., min_length=1, max_length=5000)
    page: str = Field("", max_length=300, description="Path of the page the person was on")
    failed_request_id: str = Field("", max_length=100, description="Request id of the last call that failed, if any")


def _available() -> bool:
    return bool(get_settings().SUPPORT_EMAIL) and is_email_configured()


@router.get("", summary="Can problems be reported here?")
def can_report(current_user: User = Depends(get_current_active_user)) -> dict:
    return {"available": _available()}


@router.post("", status_code=status.HTTP_201_CREATED, summary="Report a problem to support")
def report_problem(
    report: ProblemReport,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
    x_team_id: str | None = Header(None, alias="X-Team-Id"),
) -> Any:
    """Email the message to support, with who sent it, their team, the page and the request ids. Nothing is stored."""
    if not _available():
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Problem reports aren't set up on this server.")
    message = report.message.strip()
    if not message:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Describe the problem first.")

    redis, key = require_redis(), f"heliox:problem_reports:{current_user.id}"
    redis.set(key, 0, ex=3600, nx=True)
    if cast(int, redis.incr(key)) > REPORTS_PER_HOUR:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS, "You've sent several reports already. Please try again in an hour."
        )

    team = db.get(Team, select_session_team(db, current_user, x_team_id))
    reference = get_request_id()
    context = {
        "From": current_user.email,
        "Team": f"{team.name} ({team.id})" if team else "none",
        "Page": report.page or "unknown",
        "Request id": reference,
        "Last failed request": report.failed_request_id or "none",
        "Release": get_settings().SENTRY_RELEASE or "unknown",
    }
    rows = "".join(f"<li><strong>{name}:</strong> {html.escape(value)}</li>" for name, value in context.items())
    mail = send_email_alert(
        to_emails=[get_settings().SUPPORT_EMAIL],
        subject=f"Problem report from {current_user.email}",
        html_body=f'<p style="white-space: pre-wrap">{html.escape(message)}</p><ul>{rows}</ul>',
    )
    sent = asyncio.run(mail)  # sending blocks, so it runs in this request's thread
    if not sent:
        logger.error("A problem report could not be emailed", extra={"request_id": reference})
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, "Your report couldn't be sent. Please try again later.")
    return {"reference": reference}
