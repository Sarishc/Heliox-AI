"""Monthly value report (HLX-090): what Heliox saved and what the team spent last month.

Sent by email to the people who get the team's alert emails, so the person who signs the invoice
sees the value without logging in. The figures are not computed a second time here: the realized
savings come from ``realized_savings`` (the same code as ``GET /recommendations/savings``), as of
the end of the month, and spend is the sum of the team's cost snapshots for the month.
"""

from __future__ import annotations

import calendar
import html
from dataclasses import dataclass
from datetime import date, timedelta
from typing import List, Optional, Tuple
from uuid import UUID

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.cost import CostSnapshot
from app.services.realized_savings import WINDOW_DAYS, realized_savings

MAX_ITEMS = 5


@dataclass
class MonthlyValueReport:
    team_id: UUID
    team_name: str
    start_date: date
    end_date: date
    spend_usd: float
    previous_spend_usd: float
    realized_savings_usd: float
    realized_items: List[dict]  # the recommendations counted in the total: title, applied_on, realized_savings_usd
    dashboard_url: str

    @property
    def month_label(self) -> str:
        return self.start_date.strftime("%B %Y")


def month_bounds(first: date) -> Tuple[date, date]:
    return first, first.replace(day=calendar.monthrange(first.year, first.month)[1])


def previous_month(today: date) -> Tuple[date, date]:
    """First and last day of the calendar month before ``today``'s."""
    return month_bounds((today.replace(day=1) - timedelta(days=1)).replace(day=1))


def _spend(db: Session, team_id: UUID, start: date, end: date) -> float:
    total = (
        db.query(func.coalesce(func.sum(CostSnapshot.cost_usd), 0))
        .filter(CostSnapshot.team_id == team_id, CostSnapshot.date >= start, CostSnapshot.date <= end)
        .scalar()
    )
    return round(float(total or 0), 2)


def get_monthly_value_report(
    db: Session, team_id: UUID, month: date, *, dashboard_base_url: Optional[str] = None
) -> MonthlyValueReport:
    """The report for the calendar month that starts on ``month``'s first day."""
    from app.core.config import get_settings
    from app.models.team import Team

    start, end = month_bounds(month.replace(day=1))
    prev_start, prev_end = previous_month(start)
    savings = realized_savings(db, team_id, today=end + timedelta(days=1))
    # A recommendation is measured for WINDOW_DAYS after applying: one whose window ended before this
    # month began belongs to an earlier report, so it is not repeated here
    counted = sorted(
        (
            i
            for i in savings.items
            if i.counted_in_total
            and i.realized_savings_usd > 0
            and i.applied_on is not None
            and i.applied_on + timedelta(days=WINDOW_DAYS) >= start
        ),
        key=lambda i: i.realized_savings_usd,
        reverse=True,
    )
    team = db.query(Team).filter(Team.id == team_id).first()
    base = (dashboard_base_url or get_settings().FRONTEND_URL or "").rstrip("/")
    return MonthlyValueReport(
        team_id=team_id,
        team_name=team.name if team else "Your Team",
        start_date=start,
        end_date=end,
        spend_usd=_spend(db, team_id, start, end),
        previous_spend_usd=_spend(db, team_id, prev_start, prev_end),
        realized_savings_usd=round(sum(i.realized_savings_usd for i in counted), 2),
        realized_items=[
            {
                "title": i.title or i.action_type,
                "applied_on": i.applied_on.isoformat() if i.applied_on else None,
                "realized_savings_usd": i.realized_savings_usd,
            }
            for i in counted
        ],
        dashboard_url=f"{base}/roi" if base else "https://app.heliox.ai/roi",
    )


def render_monthly_value_report(report: MonthlyValueReport) -> Tuple[str, str]:
    """(subject, html body)."""
    from app.services.email_notifications import _format_currency, _html_footer_with_link, _html_header

    money = _format_currency
    rows = "".join(
        f"    <li>{html.escape(str(i['title']))} (applied {i['applied_on']}): {money(i['realized_savings_usd'])}</li>\n"
        for i in report.realized_items[:MAX_ITEMS]
    )
    body = _html_header(f"Heliox value report: {report.month_label}", "📈")
    body += f"""
  <p>Here is what Heliox did for <b>{html.escape(report.team_name)}</b> in <b>{report.month_label}</b>.</p>
  <table style="width: 100%; border-collapse: collapse; margin: 16px 0;">
    <tr><td style="padding: 8px 0;"><b>Realized savings from applied recommendations, measured up to the end of the month:</b></td><td style="color: #059669;">{money(report.realized_savings_usd)}</td></tr>
    <tr><td style="padding: 8px 0;"><b>GPU spend in {report.month_label}:</b></td><td>{money(report.spend_usd)}</td></tr>
    <tr><td style="padding: 8px 0;"><b>GPU spend the month before:</b></td><td>{money(report.previous_spend_usd)}</td></tr>
  </table>
"""
    if rows:
        body += f"  <p><b>Where the savings came from:</b></p><ul>\n{rows}  </ul>\n"
    else:
        body += "  <p>No applied recommendation has a measured saving yet.</p>\n"
    body += (
        '  <p style="font-size: 12px; color: #666;">Realized savings = (daily cost before applying a '
        "recommendation − average daily cost since) × days observed, up to 30 days, never below zero. "
        "The figure covers the days measured so far, which can include days before this month. Other changes in usage over the same period also move this number.</p>\n"
    )
    body += _html_footer_with_link(report.dashboard_url)
    subject = f"Heliox value report, {report.month_label}: {money(report.realized_savings_usd)} saved"
    return subject, body


async def send_monthly_value_report(db: Session, team_id: UUID, month: date) -> bool:
    """Email one team's report for ``month``. False when there is nothing to send; raises when delivery fails."""
    from app.services.email_notifications import send_email_alert
    from app.services.slack_notifications import _get_team_email_config

    recipients, enabled = _get_team_email_config(db, team_id)
    if not enabled:
        return False
    report = get_monthly_value_report(db, team_id, month)
    if report.spend_usd <= 0 and report.realized_savings_usd <= 0:
        return False  # nothing to say about a month without data
    subject, body = render_monthly_value_report(report)
    if not await send_email_alert(to_emails=recipients, subject=subject, html_body=body):
        # Raise so the task retries this team; a False would be taken for "nothing to send" and lose the month
        raise RuntimeError(f"Monthly value report for team {team_id} could not be delivered")
    return True
