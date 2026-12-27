"""Budget guardrails service."""

from __future__ import annotations

import calendar
import asyncio
import logging
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Optional
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.budget import BudgetEvent, BudgetPolicy
from app.models.cost import CostSnapshot
from app.models.cost import UsageSnapshot
from app.services.forecasting import MAX_HORIZON_DAYS, ForecastingService
from app.services.gpu_cost_attribution import job_hours_by_day, resource_key
from app.services.slack_notifications import SlackNotificationService

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class BudgetEvaluation:
    mtd_spend: float
    forecasted_eom_spend: float
    percent_used: float
    predicted_breach_date: Optional[date]


class BudgetGuardrailsService:
    def __init__(self, db: Session):
        self.db = db

    @staticmethod
    def _month_range(as_of: date) -> tuple[date, date]:
        start = date(as_of.year, as_of.month, 1)
        last_day = calendar.monthrange(as_of.year, as_of.month)[1]
        end = date(as_of.year, as_of.month, last_day)
        return start, end

    def _daily_costs(self, team_id: UUID, start: date, end: date) -> dict[tuple[str, str, str], float]:
        """Cost per (day, provider, gpu_type): each GPU type has its own price."""
        rows = self.db.execute(
            select(
                CostSnapshot.date,
                CostSnapshot.provider,
                CostSnapshot.gpu_type,
                func.sum(CostSnapshot.cost_usd),
            )
            .where(
                CostSnapshot.team_id == team_id,
                CostSnapshot.date >= start,
                CostSnapshot.date <= end,
            )
            .group_by(CostSnapshot.date, CostSnapshot.provider, CostSnapshot.gpu_type)
        ).all()
        costs: dict[tuple[str, str, str], float] = {}
        for row in rows:
            key = (str(row[0]), *resource_key(row[1], row[2]))
            costs[key] = costs.get(key, 0.0) + float(row[3] or 0.0)
        return costs

    def _daily_usage_shares(
        self,
        team_id: UUID,
        start: date,
        end: date,
        *,
        environment: Optional[str],
        project: Optional[str],
    ) -> tuple[dict[tuple[str, str, str], float], dict[tuple[str, str, str], float]]:
        """GPU-hours per (day, provider, gpu_type): all usage, and usage inside the budget's scope."""
        stmt = (
            select(
                UsageSnapshot.date.label("day"),
                UsageSnapshot.provider.label("provider"),
                UsageSnapshot.gpu_type.label("gpu_type"),
                func.sum(UsageSnapshot.gpu_hours).label("gpu_hours"),
            )
            .where(
                UsageSnapshot.team_id == team_id,
                UsageSnapshot.date >= start,
                UsageSnapshot.date <= end,
            )
            .group_by(UsageSnapshot.date, UsageSnapshot.provider, UsageSnapshot.gpu_type)
        )

        scoped_stmt = stmt
        if environment:
            scoped_stmt = scoped_stmt.where(UsageSnapshot.environment == environment)
        if project:
            scoped_stmt = scoped_stmt.where(UsageSnapshot.project == project)

        def _by_key(rows):
            hours: dict[tuple[str, str, str], float] = {}
            for r in rows:
                key = (str(r.day), *resource_key(r.provider, r.gpu_type))
                hours[key] = hours.get(key, 0.0) + float(r.gpu_hours or 0.0)
            return hours

        return _by_key(self.db.execute(stmt).all()), _by_key(self.db.execute(scoped_stmt).all())

    def _mtd_spend(self, policy: BudgetPolicy, start: date, end: date) -> float:
        if not policy.environment and not policy.project:
            total = self.db.execute(
                select(func.sum(CostSnapshot.cost_usd)).where(
                    CostSnapshot.team_id == policy.team_id,
                    CostSnapshot.date >= start,
                    CostSnapshot.date <= end,
                )
            ).scalar_one_or_none()
            return float(total or 0.0)

        costs = self._daily_costs(policy.team_id, start, end)
        if not costs:
            return 0.0

        environment = policy.environment.value if policy.environment else None
        total_usage, scoped_usage = self._daily_usage_shares(
            policy.team_id,
            start,
            end,
            environment=environment,
            project=policy.project,
        )
        job_shares: Optional[dict[tuple[str, str, str], float]] = None
        spend = 0.0
        for key, cost in costs.items():
            total_amount = total_usage.get(key, 0.0)
            scoped_amount = scoped_usage.get(key, 0.0)
            if total_amount > 0:
                # Share of this GPU type's own cost, so an H100 hour is not priced like a V100 hour.
                # A GPU type used only outside the scope has scoped_amount 0 and adds nothing.
                spend += cost * (scoped_amount / total_amount)
                continue
            # No usage was reported for this GPU type that day: fall back to the jobs that ran on it.
            if job_shares is None:
                job_shares = self._job_shares(
                    policy.team_id, start, end, environment=environment, project=policy.project
                )
            spend += cost * job_shares.get(key, 0.0)
        return spend

    def _job_shares(
        self,
        team_id: UUID,
        start: date,
        end: date,
        *,
        environment: Optional[str],
        project: Optional[str],
    ) -> dict[tuple[str, str, str], float]:
        """The scope's share of the jobs' GPU-hours per (day, provider, gpu_type), split as cost by model is."""
        total: dict[tuple[str, str, str], float] = {}
        scoped: dict[tuple[str, str, str], float] = {}
        for (day, provider, gpu_type), job, hours in job_hours_by_day(self.db, team_id, start, end):
            key = (str(day), provider, gpu_type)
            total[key] = total.get(key, 0.0) + hours
            if (not environment or job.environment == environment) and (not project or job.project == project):
                scoped[key] = scoped.get(key, 0.0) + hours
        return {key: scoped.get(key, 0.0) / hours for key, hours in total.items() if hours > 0}

    def _forecast_remaining_spend(self, team_id: UUID, as_of: date, month_end: date) -> list[tuple[date, float]]:
        """The team's forecast spend per day, from the first day without a finished bill to the month's end."""
        result = ForecastingService(self.db, redis_client=None).forecast_spend(
            team_id=team_id, horizon_days=MAX_HORIZON_DAYS, as_of=as_of
        )
        days = [(date.fromisoformat(point["date"]), point["value"]) for point in result.get("forecast", [])]
        return [(day, value) for day, value in days if as_of.replace(day=1) <= day <= month_end]

    def _scope_share(self, policy: BudgetPolicy, start: date, as_of: date, mtd_spend: float) -> float:
        """The part of the team's spend that falls under this budget, so far this month."""
        if not policy.environment and not policy.project:
            return 1.0
        team_total = sum(self._daily_costs(policy.team_id, start, as_of).values())
        return min(mtd_spend / team_total, 1.0) if team_total > 0 else 0.0

    def evaluate_policy(
        self,
        policy: BudgetPolicy,
        *,
        as_of: Optional[date] = None,
        send_alerts: bool = False,
    ) -> BudgetEvaluation:
        as_of = as_of or date.today()
        month_start, month_end = self._month_range(as_of)
        mtd_spend = self._mtd_spend(policy, month_start, as_of)
        budget = float(policy.monthly_budget_usd)
        percent_used = (mtd_spend / budget) if budget > 0 else 0.0

        remaining = self._forecast_remaining_spend(policy.team_id, as_of, month_end)
        share = self._scope_share(policy, month_start, as_of, mtd_spend) if remaining else 0.0
        today_so_far = self._mtd_spend(policy, as_of, as_of) if remaining else 0.0
        forecasted_eom = mtd_spend
        predicted_breach_date = None
        for day, team_spend in remaining:
            expected = team_spend * share
            if day == as_of:
                expected = max(expected - today_so_far, 0.0)  # part of today is already in the month's spend
            forecasted_eom += expected
            if budget > 0 and predicted_breach_date is None and forecasted_eom >= budget:
                predicted_breach_date = max(day, as_of)

        if send_alerts and policy.is_enabled:
            self._emit_threshold_events(
                policy,
                month_start=month_start,
                as_of=as_of,
                percent_used=percent_used,
                mtd_spend=mtd_spend,
                forecasted_eom=forecasted_eom,
                predicted_breach_date=predicted_breach_date,
            )

        return BudgetEvaluation(
            mtd_spend=mtd_spend,
            forecasted_eom_spend=forecasted_eom,
            percent_used=percent_used,
            predicted_breach_date=predicted_breach_date,
        )

    def _emit_threshold_events(
        self,
        policy: BudgetPolicy,
        *,
        month_start: date,
        as_of: date,
        percent_used: float,
        mtd_spend: float,
        forecasted_eom: float,
        predicted_breach_date: Optional[date],
    ) -> None:
        thresholds = sorted(set(policy.alert_thresholds or [0.7, 0.85, 1.0]))
        newly_crossed = []
        for threshold in thresholds:
            if percent_used < float(threshold):
                continue
            existing = self.db.execute(
                select(BudgetEvent.id).where(
                    BudgetEvent.budget_policy_id == policy.id,
                    BudgetEvent.threshold == Decimal(str(threshold)),
                    BudgetEvent.date >= month_start,
                    BudgetEvent.date <= as_of,
                )
            ).first()
            if not existing:
                newly_crossed.append(threshold)
        if not newly_crossed:
            return

        # One alert per evaluation, however many thresholds it crossed: a jump from 60% to 140%
        # is one event for the people reading Slack and email, not three identical messages.
        webhook_url = self._get_team_webhook(policy.team_id)
        email_recipients, email_enabled = self._get_team_email_config(policy.team_id)
        delivered_via = "none"
        if webhook_url:
            slack_service = SlackNotificationService(webhook_url=webhook_url)
            slack_delivered = self._send_budget_alert(
                slack_service,
                policy=policy,
                mtd_spend=mtd_spend,
                forecasted_eom_spend=forecasted_eom,
                percent_used=percent_used,
                predicted_breach_date=predicted_breach_date,
            )
            if slack_delivered:
                delivered_via = "slack"
        if email_enabled and email_recipients:
            email_delivered = self._send_budget_alert_email(
                to_emails=email_recipients,
                policy=policy,
                mtd_spend=mtd_spend,
                forecasted_eom_spend=forecasted_eom,
                percent_used=percent_used,
                predicted_breach_date=predicted_breach_date,
            )
            if email_delivered:
                delivered_via = f"{delivered_via},email" if delivered_via != "none" else "email"

        # Record every crossed threshold, so later evaluations this month do not alert for them again
        for threshold in newly_crossed:
            self.db.add(
                BudgetEvent(
                    team_id=policy.team_id,
                    budget_policy_id=policy.id,
                    date=as_of,
                    threshold=Decimal(str(threshold)),
                    spend_usd=Decimal(str(round(mtd_spend, 2))),
                    budget_usd=policy.monthly_budget_usd,
                    predicted_breach_date=predicted_breach_date,
                    delivered_via=delivered_via,
                )
            )
        self.db.commit()

        # Publish one SSE event for the highest threshold crossed (fire-and-forget, never blocks the budget flow)
        threshold = newly_crossed[-1]
        try:
            from app.core.events import EventType, HelioxEvent, publish_event_sync

            evt_type = EventType.BUDGET_BREACH if float(threshold) >= 1.0 else EventType.BUDGET_WARNING
            publish_event_sync(
                str(policy.team_id),
                HelioxEvent(
                    event_type=evt_type,
                    team_id=str(policy.team_id),
                    payload={
                        "policy_id": str(policy.id),
                        "project": policy.project or "all",
                        "environment": (policy.environment.value if policy.environment else "all"),
                        "threshold_pct": round(float(threshold) * 100),
                        "percent_used": round(percent_used * 100, 1),
                        "mtd_spend_usd": round(mtd_spend, 2),
                        "budget_usd": float(policy.monthly_budget_usd),
                        "predicted_breach_date": (str(predicted_breach_date) if predicted_breach_date else None),
                    },
                ),
            )
        except Exception as _pub_err:
            logger.debug("budget_guardrails: SSE publish skipped — %s", _pub_err)

    def _get_team_webhook(self, team_id: UUID) -> Optional[str]:
        from app.services.webhook_secrets import get_webhook_url

        return get_webhook_url(self.db, team_id)

    def _get_team_email_config(self, team_id: UUID) -> tuple[list, bool]:
        from app.services.slack_notifications import (
            _get_team_email_config as get_email_config,
        )

        return get_email_config(self.db, team_id)

    def _send_budget_alert_email(
        self,
        *,
        to_emails: list,
        policy: BudgetPolicy,
        mtd_spend: float,
        forecasted_eom_spend: float,
        percent_used: float,
        predicted_breach_date: Optional[date],
    ) -> bool:
        from app.services.email_notifications import send_budget_alert_email

        async def _send():
            return await send_budget_alert_email(
                to_emails=to_emails,
                env_label=policy.environment.value if policy.environment else "all",
                project_label=policy.project or "all",
                budget=float(policy.monthly_budget_usd),
                mtd_spend=mtd_spend,
                percent_used=percent_used,
                forecasted_eom=forecasted_eom_spend,
                predicted_breach_date=predicted_breach_date,
            )

        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None
        if loop and loop.is_running():
            return asyncio.run_coroutine_threadsafe(_send(), loop).result()
        return asyncio.run(_send())

    @staticmethod
    def _send_budget_alert(
        slack_service: SlackNotificationService,
        *,
        policy: BudgetPolicy,
        mtd_spend: float,
        forecasted_eom_spend: float,
        percent_used: float,
        predicted_breach_date: Optional[date],
    ) -> bool:
        async def _send():
            return await slack_service.send_budget_alert(
                policy=policy,
                mtd_spend=mtd_spend,
                forecasted_eom_spend=forecasted_eom_spend,
                percent_used=percent_used,
                predicted_breach_date=predicted_breach_date,
            )

        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None
        if loop and loop.is_running():
            return asyncio.run_coroutine_threadsafe(_send(), loop).result()
        return asyncio.run(_send())

    def list_status(
        self, team_id: UUID, *, as_of: Optional[date] = None
    ) -> list[tuple[BudgetPolicy, BudgetEvaluation]]:
        policies = (
            self.db.query(BudgetPolicy).filter(BudgetPolicy.team_id == team_id, BudgetPolicy.is_enabled.is_(True)).all()
        )
        return [(policy, self.evaluate_policy(policy, as_of=as_of)) for policy in policies]
