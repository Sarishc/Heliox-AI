"""Predictive anomaly detection for spend/utilization."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Dict, List, Optional
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.cost import CostSnapshot, UsageSnapshot
from app.models.team import Team


@dataclass(frozen=True)
class AnomalyResult:
    anomalies: List[Dict]
    breach_probability: float
    projected_monthly_spend: float
    budget_usd_monthly: Optional[float]


class AnomalyDetectionService:
    """Detect abnormal spend/utilization and predict budget breach."""

    BASELINE_DAYS = 14
    MIN_POINTS = 7
    BREACH_ALERT_THRESHOLD = 0.7
    SPIKE_STD_MULTIPLIER = 2.0
    # A spike must also be this far above the baseline mean. Without it a perfectly steady
    # resource (zero variance) could never spike, and a noisy one would on ordinary variation.
    SPIKE_MIN_RATIO = 1.25
    SEVERE_RATIO = 3.0
    # Alerts judge only the newest day of data, and only if it is this recent: cost data can
    # land a day late, so "newest" is today or yesterday. Older data is not alerted on.
    ALERT_MAX_DATA_AGE_DAYS = 1

    def __init__(self, db: Session):
        self.db = db

    def detect(self, *, team_id: UUID, lookback_days: Optional[int] = None) -> AnomalyResult:
        """
        Spend and utilization spikes, each day judged against the 14 calendar days before it.

        Spend is checked per (provider, gpu_type) so a spike names the resource that caused it.

        - `lookback_days=None` (alerts, the default): only the newest day of each series, as
          before, so a spike is reported while it is the latest data and not again once a newer
          day arrives.
        - `lookback_days=N` (dashboard): every day in the last N days, today included.
        """
        end_date = date.today()
        alert_mode = lookback_days is None
        if alert_mode:
            since = end_date - timedelta(days=self.ALERT_MAX_DATA_AGE_DAYS)
        else:
            since = end_date - timedelta(days=max(lookback_days, 1) - 1)
        start_date = since - timedelta(days=self.BASELINE_DAYS)

        spend_series = self._daily_series(
            CostSnapshot,
            CostSnapshot.cost_usd,
            CostSnapshot.date,
            team_id,
            start_date,
            end_date,
        )
        usage_series = self._daily_series(
            UsageSnapshot,
            UsageSnapshot.gpu_hours,
            UsageSnapshot.date,
            team_id,
            start_date,
            end_date,
        )

        anomalies: List[Dict] = []
        for (provider, gpu_type), series in self._daily_series_by_resource(team_id, start_date, end_date).items():
            anomalies.extend(
                self._detect_spikes(
                    series, "spend", since, latest_only=alert_mode, provider=provider, gpu_type=gpu_type
                )
            )
        anomalies.extend(self._detect_spikes(usage_series, "utilization", since, latest_only=alert_mode))
        anomalies.sort(key=lambda a: (a["date"], a.get("excess_usd", 0.0)), reverse=True)

        team = self.db.query(Team).filter(Team.id == team_id).first()
        budget = float(team.monthly_budget_usd) if team and team.monthly_budget_usd else None
        projected_monthly_spend, breach_probability = self._breach_probability(spend_series, budget)

        if budget and breach_probability >= self.BREACH_ALERT_THRESHOLD:
            anomalies.append(
                {
                    "type": "budget_breach_risk",
                    "message": "Projected spend is likely to breach the monthly budget.",
                    "severity": "high",
                    "probability": round(breach_probability, 2),
                }
            )

        return AnomalyResult(
            anomalies=anomalies,
            breach_probability=round(breach_probability, 2),
            projected_monthly_spend=round(projected_monthly_spend, 2),
            budget_usd_monthly=round(budget, 2) if budget is not None else None,
        )

    def should_alert(self, result: AnomalyResult) -> bool:
        return bool(result.anomalies)

    def _daily_series(
        self, model, metric, date_field, team_id: UUID, start_date: date, end_date: date
    ) -> List[tuple[date, float]]:
        stmt = (
            select(date_field, func.sum(metric).label("total"))
            .where(
                model.team_id == team_id,
                date_field >= start_date,
                date_field <= end_date,
            )
            .group_by(date_field)
            .order_by(date_field)
        )
        rows = self.db.execute(stmt).all()
        return [(row[0], float(row[1] or 0.0)) for row in rows]

    def _daily_series_by_resource(
        self, team_id: UUID, start_date: date, end_date: date
    ) -> Dict[tuple[str, str], List[tuple[date, float]]]:
        stmt = (
            select(CostSnapshot.date, CostSnapshot.provider, CostSnapshot.gpu_type, func.sum(CostSnapshot.cost_usd))
            .where(CostSnapshot.team_id == team_id, CostSnapshot.date >= start_date, CostSnapshot.date <= end_date)
            .group_by(CostSnapshot.date, CostSnapshot.provider, CostSnapshot.gpu_type)
            .order_by(CostSnapshot.date)
        )
        series: Dict[tuple[str, str], List[tuple[date, float]]] = {}
        for day, provider, gpu_type, total in self.db.execute(stmt).all():
            series.setdefault((provider, gpu_type), []).append((day, float(total or 0.0)))
        return series

    def _detect_spikes(
        self,
        series: List[tuple[date, float]],
        label: str,
        since: date,
        latest_only: bool = False,
        provider: Optional[str] = None,
        gpu_type: Optional[str] = None,
    ) -> List[Dict]:
        """
        Days on or after `since` that sit well above the mean of the 14 calendar days before them.

        Days with no row are left out of the baseline rather than counted as zero, so a resource
        that runs only some days is compared with its active days.
        """
        found: List[Dict] = []
        for index, (day, value) in enumerate(series):
            if day < since or (latest_only and index != len(series) - 1):
                continue
            window_start = day - timedelta(days=self.BASELINE_DAYS)
            baseline = [v for d, v in series[:index] if d >= window_start]
            if len(baseline) < self.MIN_POINTS - 1:
                continue
            mean = sum(baseline) / len(baseline)
            std = (sum((v - mean) ** 2 for v in baseline) / len(baseline)) ** 0.5
            if mean <= 0 or value <= mean + self.SPIKE_STD_MULTIPLIER * std or value < mean * self.SPIKE_MIN_RATIO:
                continue
            ratio = value / mean
            anomaly: Dict = {
                "type": f"{label}_spike",
                "date": str(day),
                "severity": "high" if ratio >= self.SEVERE_RATIO else "medium",
                "value": round(value, 2),
                "baseline_mean": round(mean, 2),
                "baseline_std": round(std, 2),
                "ratio": round(ratio, 2),
            }
            if label == "spend":
                resource = f"{(provider or '').upper()} {(gpu_type or '').upper()}".strip()
                anomaly.update(
                    provider=provider,
                    gpu_type=gpu_type,
                    excess_usd=round(value - mean, 2),
                    message=(
                        f"Spend on {resource} was ${value:,.2f} on {day}, "
                        f"{ratio:.1f}x its usual ${mean:,.2f} a day."
                    ),
                )
            else:
                anomaly["message"] = (
                    f"{label.capitalize()} was {value:,.1f} GPU-hours on {day}, {ratio:.1f}x the usual {mean:,.1f}."
                )
            found.append(anomaly)
        return found

    def _breach_probability(
        self, spend_series: List[tuple[date, float]], budget: Optional[float]
    ) -> tuple[float, float]:
        if not spend_series:
            return 0.0, 0.0
        recent = [value for _, value in spend_series[-7:]]
        avg_daily = sum(recent) / len(recent) if recent else 0.0
        projected_monthly = avg_daily * 30.0
        if not budget or budget <= 0:
            return projected_monthly, 0.0
        ratio = (projected_monthly - budget) / budget
        probability = 1 / (1 + (2.71828 ** (-4 * ratio)))
        return projected_monthly, min(max(probability, 0.0), 1.0)
