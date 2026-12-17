"""Team-scoped Slack webhook and email alert management."""

import asyncio
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.auth.deps import get_current_active_user
from app.core.audit import record_done
from app.core.db import get_db
from app.core.rate_limit import is_rate_limited
from app.core.tenant import require_team_access
from app.models.alert_settings import AlertSettings
from app.models.team_member import TeamRole
from app.schemas.alert_settings import (
    EmailAlertsRequest,
    EmailAlertsResponse,
    SlackWebhookRequest,
    SlackWebhookResponse,
    _mask_email_recipients,
)
from app.services.email_notifications import _recipients_list, send_test_alert_email
from app.services.slack_notifications import SlackNotificationService
from app.services.webhook_secrets import get_webhook_url, mask_webhook, set_webhook_url

router = APIRouter()

TESTS_PER_MINUTE = 3  # per person

Delivery = Literal["sent", "failed", "not_set_up"]


class TestAlertRequest(BaseModel):
    __test__ = False  # not a pytest class
    team_id: UUID


class TestAlertResponse(BaseModel):
    __test__ = False
    slack: Delivery
    email: Delivery


def _record(db: Session, user: Any, team_id: UUID, action: str, metadata: dict | None = None) -> None:
    record_done(db, team_id=team_id, actor_type="user", actor_id=str(user.id), action=action, metadata=metadata)


@router.post("/test", response_model=TestAlertResponse, summary="Send a test alert")
def send_test_alert(
    payload: TestAlertRequest,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_active_user),
) -> Any:
    """
    Send one test message to each channel the team has set up, and say what happened (owner/admin only).

    The test email goes to the person asking. The recipients are typed in by hand and may be anyone, so a
    button that mails them at will could be used against strangers.
    """
    team_id = payload.team_id
    require_team_access(
        db,
        user=current_user,
        team_id=team_id,
        allowed_roles=[TeamRole.OWNER, TeamRole.ADMIN],
    )
    webhook_url = get_webhook_url(db, team_id)
    # The team's own setting, not whether this server can send: a server that can't must show as "failed"
    settings = db.query(AlertSettings).filter(AlertSettings.team_id == team_id).first()
    recipients = _recipients_list(settings.email_recipients) if settings and settings.enable_email else []
    if not webhook_url and not recipients:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Set up Slack or email alerts first")
    limited, retry_after = is_rate_limited(f"alert-test:{current_user.id}", "/alerts/test", TESTS_PER_MINUTE)
    if limited:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            f"Too many test alerts. Try again in {retry_after} seconds.",
            headers={"Retry-After": str(retry_after)},
        )

    async def send() -> dict[str, Delivery]:
        result: dict[str, Delivery] = {"slack": "not_set_up", "email": "not_set_up"}
        if webhook_url:
            result["slack"] = "sent" if await SlackNotificationService(webhook_url).send_test_alert() else "failed"
        if recipients:
            result["email"] = "sent" if await send_test_alert_email(to_email=current_user.email) else "failed"
        return result

    result = asyncio.run(send())  # this route runs in a worker thread, which has no event loop of its own
    _record(db, current_user, team_id, "alert_test_sent", dict(result))
    return result


@router.post("/webhook", response_model=SlackWebhookResponse, status_code=status.HTTP_201_CREATED)
def set_slack_webhook(
    payload: SlackWebhookRequest,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_active_user),
) -> Any:
    team_id = payload.team_id
    require_team_access(
        db,
        user=current_user,
        team_id=team_id,
        allowed_roles=[TeamRole.OWNER, TeamRole.ADMIN],
    )
    set_webhook_url(db, team_id, payload.slack_webhook_url)
    _record(db, current_user, team_id, "slack_alerts_set")
    return SlackWebhookResponse(
        team_id=team_id,
        configured=True,
        masked_webhook_url=mask_webhook(payload.slack_webhook_url),
    )


@router.get("/webhook", response_model=SlackWebhookResponse)
def get_slack_webhook(
    team_id: UUID = Query(...),
    db: Session = Depends(get_db),
    current_user=Depends(get_current_active_user),
) -> Any:
    require_team_access(
        db,
        user=current_user,
        team_id=team_id,
        allowed_roles=[TeamRole.OWNER, TeamRole.ADMIN],
    )
    webhook_url = get_webhook_url(db, team_id)
    return SlackWebhookResponse(
        team_id=team_id,
        configured=bool(webhook_url),
        masked_webhook_url=mask_webhook(webhook_url),
    )


@router.delete("/webhook", status_code=status.HTTP_204_NO_CONTENT)
def delete_slack_webhook(
    team_id: UUID = Query(...),
    db: Session = Depends(get_db),
    current_user=Depends(get_current_active_user),
) -> None:
    require_team_access(
        db,
        user=current_user,
        team_id=team_id,
        allowed_roles=[TeamRole.OWNER, TeamRole.ADMIN],
    )
    set_webhook_url(db, team_id, None)
    _record(db, current_user, team_id, "slack_alerts_removed")


# --- Email alerts ---


@router.get("/email", response_model=EmailAlertsResponse)
def get_email_alerts(
    team_id: UUID = Query(...),
    db: Session = Depends(get_db),
    current_user=Depends(get_current_active_user),
) -> Any:
    """Get email alert settings for the team (owner/admin only)."""
    require_team_access(
        db,
        user=current_user,
        team_id=team_id,
        allowed_roles=[TeamRole.OWNER, TeamRole.ADMIN],
    )
    settings = db.query(AlertSettings).filter(AlertSettings.team_id == team_id).first()
    if not settings:
        return EmailAlertsResponse(
            team_id=team_id,
            enabled=False,
            recipient_count=0,
            masked_recipients=None,
        )
    count, masked = _mask_email_recipients(settings.email_recipients)
    return EmailAlertsResponse(
        team_id=team_id,
        enabled=bool(settings.enable_email and settings.email_recipients),
        recipient_count=count,
        masked_recipients=masked,
    )


@router.post("/email", response_model=EmailAlertsResponse, status_code=status.HTTP_201_CREATED)
def set_email_alerts(
    payload: EmailAlertsRequest,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_active_user),
) -> Any:
    """Enable email alerts and set recipients (owner/admin only)."""
    require_team_access(
        db,
        user=current_user,
        team_id=payload.team_id,
        allowed_roles=[TeamRole.OWNER, TeamRole.ADMIN],
    )
    settings = db.query(AlertSettings).filter(AlertSettings.team_id == payload.team_id).first()
    if not settings:
        settings = AlertSettings(team_id=payload.team_id)
        db.add(settings)
    settings.enable_email = payload.enable_email
    # Normalize: comma-separated, dedupe, trim
    recipients = [e.strip().lower() for e in payload.email_recipients.split(",") if e.strip() and "@" in e]
    seen = set()
    unique = []
    for e in recipients:
        if e not in seen:
            seen.add(e)
            unique.append(e)
    settings.email_recipients = ", ".join(unique) if unique else None
    if not settings.email_recipients:
        settings.enable_email = False
    db.commit()
    db.refresh(settings)
    count, masked = _mask_email_recipients(settings.email_recipients)
    _record(db, current_user, payload.team_id, "email_alerts_set", {"recipients": count})
    return EmailAlertsResponse(
        team_id=payload.team_id,
        enabled=bool(settings.enable_email),
        recipient_count=count,
        masked_recipients=masked,
    )


@router.delete("/email", status_code=status.HTTP_204_NO_CONTENT)
def delete_email_alerts(
    team_id: UUID = Query(...),
    db: Session = Depends(get_db),
    current_user=Depends(get_current_active_user),
) -> None:
    """Disable email alerts for the team (owner/admin only)."""
    require_team_access(
        db,
        user=current_user,
        team_id=team_id,
        allowed_roles=[TeamRole.OWNER, TeamRole.ADMIN],
    )
    settings = db.query(AlertSettings).filter(AlertSettings.team_id == team_id).first()
    if settings:
        settings.enable_email = False
        settings.email_recipients = None
        db.commit()
        _record(db, current_user, team_id, "email_alerts_disabled")
