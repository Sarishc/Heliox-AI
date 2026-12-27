"""Integration health (HLX-079): is each data source still delivering, and if not, why?

Per connection: last successful sync, rows imported by the latest successful sync, the last error
explained in plain words, and a stale flag when no successful sync happened for STALE_AFTER.

alert_stale_integrations() sends one Slack/email alert per stale episode. An episode is identified
by the connection and the last successful sync it went stale after; a recovery followed by a new
stall is a new episode. The marker is an audit-log row written only after a successful delivery, so
a failed delivery is retried on the next check.
"""

from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Literal, Optional
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.core.audit import record_audit_event
from app.integrations.base import IntegrationStatus, SyncStatus
from app.integrations.models import IntegrationConnection, IntegrationSyncRun
from app.models.audit_log import AuditLog

logger = logging.getLogger(__name__)

STALE_AFTER = timedelta(hours=36)
# A worker normally starts a queued sync within seconds
WAITING_AFTER = timedelta(minutes=5)
ALERT_ACTION = "integration_stale_alerted"
_DETAIL_MAX = 300

# (pattern, plain message). First match wins; patterns are matched case-insensitively.
_EXPLANATIONS: List[tuple[str, str]] = [
    # Nebius and CoreWeave errors are written for the customer already
    (
        r"storage\.viewer|Nebius doesn't accept this key",
        "Nebius refused access. Check the key and that its service "
        "account has the role storage.viewer on the export bucket.",
    ),
    (
        r"Enter your price per GPU-hour",
        "CoreWeave reports hours, not dollars, and a GPU you used has no price yet. "
        "Remove this connection and add it again with a price for every GPU type.",
    ),
    (
        r"CoreWeave (refused|doesn't accept)",
        "CoreWeave refused access. The token needs the Billing Viewer role, and "
        "CoreWeave support has to turn on the FOCUS export for your organization.",
    ),
    (r"decrypt", "Heliox couldn't read this connection's saved credentials. Re-enter them."),
    (
        r"ExpiredToken|InvalidClientTokenId|SignatureDoesNotMatch|UnrecognizedClientException"
        r"|security token .* (expired|invalid)",
        "The AWS credentials are invalid or expired. Update the access key or role in this connection.",
    ),
    (
        r"AccessDenied|not authorized to perform",
        "AWS refused access: the role Heliox uses is missing a permission. Check that its IAM policy allows "
        "Cost Explorer (ce:GetCostAndUsage) and reading the billing export bucket.",
    ),
    (r"NoSuchBucket", "The S3 bucket for the billing export doesn't exist or was renamed. Check the bucket name."),
    (
        r"Not found: (Table|Dataset)",
        "The Google Cloud billing export table wasn't found. Check the project, dataset and table names, and "
        "that billing export to BigQuery is turned on.",
    ),
    (
        r"PERMISSION_DENIED|403 .*(BigQuery|Permission denied)|bigquery.*permission",
        "Google Cloud refused access: the service account needs BigQuery Data Viewer on the billing "
        "export dataset and BigQuery Job User on the project.",
    ),
    (
        r"AADSTS|invalid_client|ClientSecretCredential",
        "The Azure credentials were rejected. Check the tenant ID, client ID and client secret (secrets expire).",
    ),
    (
        r"AuthorizationFailed|does not have authorization",
        "Azure refused access: the app registration needs the Cost Management Reader role on the subscription.",
    ),
    (
        r"not in US dollars",
        "This account isn't billed in US dollars. Heliox counts in USD and doesn't convert currencies, so nothing "
        "was imported. Connect an account that is billed in USD, or upload its costs in USD as a CSV.",
    ),
    (
        r"timed? ?out|Timeout|ConnectError|Connection (refused|reset)",
        "The provider didn't respond in time. Heliox retries on the next sync; if this keeps happening, check "
        "the provider's status page.",
    ),
]


# Provider errors can echo credentials. The detail is shown to every team member, so these are
# removed before it is shortened (shortening first could cut a secret in half and slip past).
_SECRETS: List[tuple[str, str]] = [
    (r"\b(AKIA|ASIA)[A-Z0-9]{16}\b", "[redacted key id]"),
    (r"(?i)\bBearer\s+[^\s'\"]+", "Bearer [redacted]"),
    (r"(?i)-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(-----END [A-Z ]*PRIVATE KEY-----|$)", "[redacted private key]"),
    (r"://[^/\s:@]+:[^/\s@]+@", "://[redacted]@"),
    (r"(https?://[^\s?'\"]+)\?[^\s'\"]+", r"\1?[redacted]"),
    (
        r"(?i)\b([\w-]*(secret|token|password|passwd|signature|sig|api[_-]?key|access[_-]?key|credential)[\w-]*)"
        r"(\s*[=:]\s*)(\"[^\"]*\"|'[^']*'|[^\s&,;'\"]+)",
        r"\1\3[redacted]",
    ),
]


def redact(text: str) -> str:
    for pattern, replacement in _SECRETS:
        text = re.sub(pattern, replacement, text, flags=re.DOTALL)
    return text


def plain_error(raw: Optional[str]) -> Optional[Dict[str, str]]:
    """{'message': plain words, 'detail': the redacted, shortened technical error}, or None."""
    if not raw:
        return None
    clean = redact(raw)
    detail = clean if len(clean) <= _DETAIL_MAX else clean[: _DETAIL_MAX - 1] + "…"
    for pattern, message in _EXPLANATIONS:
        if re.search(pattern, raw, flags=re.IGNORECASE):
            return {"message": message, "detail": detail}
    return {"message": "The last sync failed.", "detail": detail}


class ConnectionHealth(BaseModel):
    connection_id: UUID
    name: str
    provider: str
    health: Literal["healthy", "failing", "stale", "pending", "disabled"]
    stale: bool
    stale_hours: Optional[int] = None  # whole hours since the last successful sync (or since added)
    last_successful_sync_at: Optional[datetime] = None
    last_sync_at: Optional[datetime] = None
    rows_imported_last_sync: Optional[int] = None
    error: Optional[Dict[str, str]] = None
    # HLX-030: the sync in progress, if any. "waiting": queued for a while and no worker has started it.
    sync: Optional[Literal["queued", "waiting", "running", "retrying"]] = None
    sync_since: Optional[datetime] = None


class HealthSummaryResponse(BaseModel):
    stale_after_hours: int = int(STALE_AFTER.total_seconds() // 3600)
    connections: List[ConnectionHealth] = []


def _aware(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)  # SQLite returns naive UTC


def _status(value: Any) -> str:
    return getattr(value, "value", value)


def _rows_last_success(db: Session, connection_id: UUID) -> Optional[int]:
    run = (
        db.query(IntegrationSyncRun)
        .filter(
            IntegrationSyncRun.connection_id == connection_id,
            IntegrationSyncRun.status.in_([SyncStatus.SUCCESS, SyncStatus.PARTIAL]),
        )
        .order_by(IntegrationSyncRun.started_at.desc())
        .first()
    )
    if run is None or not run.metrics_json:
        return None
    saved = run.metrics_json.get("records_saved")
    return int(saved) if isinstance(saved, (int, float)) else None


def _open_sync(db: Session, connection_id: UUID, now: datetime) -> Dict[str, Any]:
    """The state of the connection's latest sync, if it hasn't ended."""
    run = (
        db.query(IntegrationSyncRun)
        .filter(IntegrationSyncRun.connection_id == connection_id, IntegrationSyncRun.pipeline == "legacy")
        .order_by(IntegrationSyncRun.started_at.desc())
        .first()
    )
    if run is None or _status(run.status) != SyncStatus.RUNNING.value:
        return {}
    since = _aware(run.started_at)
    if run.fetch_started_at is None:
        state = "waiting" if now - since > WAITING_AFTER else "queued"
    else:
        state = "retrying" if run.error else "running"
    return {"sync": state, "sync_since": since}


def _assess(db: Session, c: IntegrationConnection, now: datetime) -> ConnectionHealth:
    last_ok = _aware(c.last_successful_sync_at)
    reference = last_ok or _aware(c.created_at)
    disabled = _status(c.status) == IntegrationStatus.DISABLED.value
    age = now - reference if reference else None
    stale = bool(not disabled and age is not None and age > STALE_AFTER)
    if disabled:
        health = "disabled"
    elif stale:
        health = "stale"
    elif c.last_error or _status(c.status) == IntegrationStatus.ERROR.value:
        health = "failing"
    elif last_ok is None:
        health = "pending"
    else:
        health = "healthy"
    return ConnectionHealth(
        connection_id=c.id,
        name=c.name,
        provider=_status(c.provider),
        health=health,
        stale=stale,
        stale_hours=int(age.total_seconds() // 3600) if stale and age else None,
        last_successful_sync_at=last_ok,
        last_sync_at=_aware(c.last_sync_at),
        rows_imported_last_sync=_rows_last_success(db, c.id) if last_ok else None,
        error=plain_error(c.last_error) if health in ("failing", "stale") else None,
        **_open_sync(db, c.id, now),
    )


def _live_connections(db: Session, team_id: Optional[UUID] = None) -> List[IntegrationConnection]:
    q = db.query(IntegrationConnection).filter(IntegrationConnection.deleted_at.is_(None))
    if team_id is not None:
        q = q.filter(IntegrationConnection.team_id == team_id)
    return q.order_by(IntegrationConnection.created_at).all()


def health_summary(db: Session, team_id: UUID, now: Optional[datetime] = None) -> List[ConnectionHealth]:
    now = now or datetime.now(timezone.utc)
    return [_assess(db, c, now) for c in _live_connections(db, team_id)]


# ── Stale alert ──────────────────────────────────────────────────────────────


def _episode(connection: IntegrationConnection) -> str:
    last_ok = _aware(connection.last_successful_sync_at)
    return last_ok.isoformat() if last_ok else "never"


def _alerted_episodes(db: Session, team_id: UUID) -> set[tuple[str, str]]:
    """(connection_id, episode) pairs already alerted for a team; read once per team per run."""
    rows = db.query(AuditLog.event_metadata).filter(AuditLog.team_id == team_id, AuditLog.action == ALERT_ACTION)
    return {(str((m or {}).get("connection_id")), str((m or {}).get("episode"))) for (m,) in rows}


def _slack_escape(text: str) -> str:
    # Slack mrkdwn: a connection named "<!channel>" must not ping anyone or render a link
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


async def _deliver(db: Session, team_id: UUID, subject: str, lines: List[str]) -> bool:
    """Send to the team's configured Slack webhook and alert email recipients. True if any arrived."""
    from html import escape

    from app.services.email_notifications import send_email_alert
    from app.services.slack_notifications import (
        SlackNotificationService,
        _get_team_email_config,
        _get_team_slack_config,
    )

    webhook_url, _, slack_enabled = _get_team_slack_config(db, team_id)
    recipients, email_enabled = _get_team_email_config(db, team_id)
    delivered = False
    if slack_enabled and webhook_url:
        safe_subject, safe_lines = _slack_escape(subject), [_slack_escape(line) for line in lines]
        text = safe_subject + "\n" + "\n".join(safe_lines)
        blocks = [
            {"type": "section", "text": {"type": "mrkdwn", "text": f"*{safe_subject}*\n" + "\n".join(safe_lines)}}
        ]
        slack_ok = await SlackNotificationService(webhook_url=webhook_url)._send_slack_message(blocks, text)
        delivered = delivered or bool(slack_ok)
    if email_enabled and recipients:
        body = f"<h2>{escape(subject)}</h2>" + "".join(f"<p>{escape(line)}</p>" for line in lines)
        email_ok = await send_email_alert(to_emails=recipients, subject=subject, html_body=body)
        delivered = delivered or bool(email_ok)
    return delivered


async def alert_stale_integrations(db: Session, now: Optional[datetime] = None) -> int:
    """Alert once per stale episode, across all teams. Returns how many alerts were delivered."""
    now = now or datetime.now(timezone.utc)
    delivered = 0
    alerted: Dict[UUID, set[tuple[str, str]]] = {}
    for connection in _live_connections(db):
        health = _assess(db, connection, now)
        if not health.stale:
            continue
        if connection.team_id not in alerted:
            alerted[connection.team_id] = _alerted_episodes(db, connection.team_id)
        if (str(connection.id), _episode(connection)) in alerted[connection.team_id]:
            continue
        since = (
            f"since {health.last_successful_sync_at:%Y-%m-%d %H:%M} UTC"
            if health.last_successful_sync_at
            else "since it was added"
        )
        subject = f"Heliox: {connection.name} has not synced for {health.stale_hours} hours"
        lines = [
            f"No successful {health.provider.upper()} sync {since}, so spend from this source is missing from "
            "dashboards, budgets and alerts.",
        ]
        if health.error:
            lines.append(f"Last error: {health.error['message']}")
        lines.append("Open Settings → Integrations in Heliox to fix it or press Sync now.")
        try:
            ok = await _deliver(db, connection.team_id, subject, lines)
        except Exception:  # one team's broken channel must not stop the others
            logger.exception("Stale-integration alert failed for connection %s", connection.id)
            ok = False
        if not ok:
            continue
        record_audit_event(
            db,
            team_id=connection.team_id,
            actor_type="system",
            actor_id=None,
            action=ALERT_ACTION,
            metadata={"connection_id": str(connection.id), "episode": _episode(connection)},
        )
        alerted[connection.team_id].add((str(connection.id), _episode(connection)))
        delivered += 1
    return delivered
