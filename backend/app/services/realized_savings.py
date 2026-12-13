"""Realized savings for applied recommendations (HLX-089).

When a recommendation is applied we record the affected GPU group's baseline: its average daily
cost over the BASELINE_DAYS before the apply day. Afterwards:

    realized = max(0, (baseline - average actual daily cost) x days observed)

over at most WINDOW_DAYS finished days after the apply day. Only days with cost data count, on
both sides, so a gap in ingestion neither inflates nor hides savings. "Today" is excluded because
its data is still arriving.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import List, Literal, Optional
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.cost import CostSnapshot
from app.models.recommendation_action import RecommendationAction

BASELINE_DAYS = 14
WINDOW_DAYS = 30
MEASURING_DAYS = 7


def _daily_costs(db: Session, team_id: UUID, provider: str, gpu_type: str, start: date, end: date) -> dict:
    """{date: cost} for one team's provider/GPU group, inclusive range, matched case-insensitively."""
    if end < start:
        return {}
    stmt = (
        select(CostSnapshot.date, func.sum(CostSnapshot.cost_usd))
        .where(
            CostSnapshot.team_id == team_id,
            func.lower(CostSnapshot.provider) == provider.lower().strip(),
            func.lower(CostSnapshot.gpu_type) == gpu_type.lower().strip(),
            CostSnapshot.date >= start,
            CostSnapshot.date <= end,
        )
        .group_by(CostSnapshot.date)
    )
    out = {}
    for row in db.execute(stmt).all():
        day, cost = row[0], row[1]
        if isinstance(day, date) and cost is not None:
            out[day] = float(cost)
    return out


def capture_baseline(
    db: Session, team_id: UUID, provider: Optional[str], gpu_type: Optional[str], applied_on: date
) -> Optional[dict]:
    """Baseline for a GPU group as of the apply day, or None without a group or cost history."""
    if not provider or not gpu_type:
        return None
    costs = _daily_costs(
        db, team_id, provider, gpu_type, applied_on - timedelta(days=BASELINE_DAYS), applied_on - timedelta(days=1)
    )
    if not costs:
        return None
    return {
        "applied_on": applied_on.isoformat(),
        "provider": provider,
        "gpu_type": gpu_type,
        "daily_cost_usd": round(sum(costs.values()) / len(costs), 2),
        "days": len(costs),
    }


class RealizedSavingsItem(BaseModel):
    action_id: str
    title: Optional[str] = None
    action_type: str
    provider: Optional[str] = None
    gpu_type: Optional[str] = None
    applied_on: Optional[date] = None
    estimated_savings_usd: float = 0.0
    baseline_daily_cost_usd: Optional[float] = None
    actual_daily_cost_usd: Optional[float] = None
    days_observed: int = 0
    realized_savings_usd: float = 0.0
    realized_7d_usd: Optional[float] = None
    realized_30d_usd: Optional[float] = None
    status: Literal["measuring", "realized", "no_saving", "no_baseline"]


class RealizedSavingsResponse(BaseModel):
    total_realized_usd: float = 0.0
    items: List[RealizedSavingsItem] = []
    method: str = (
        f"Baseline = average daily cost of the affected provider/GPU type over the {BASELINE_DAYS} days "
        f"before applying. Realized = (baseline - average daily cost since) x days observed, up to "
        f"{WINDOW_DAYS} days, never below zero. Other changes in usage over the same period also move this number."
    )


def _saving(baseline: float, costs: List[float]) -> float:
    return round(max(0.0, sum(baseline - c for c in costs)), 2)


def realized_savings(db: Session, team_id: UUID, today: Optional[date] = None) -> RealizedSavingsResponse:
    today = today or date.today()
    actions = (
        db.query(RecommendationAction)
        .filter(RecommendationAction.team_id == team_id, RecommendationAction.status == "applied")
        .order_by(RecommendationAction.created_at.desc())
        .all()
    )
    items: List[RealizedSavingsItem] = []
    for action in actions:
        snapshot = action.recommendation_snapshot or {}
        baseline = snapshot.get("baseline") or None
        common = dict(
            action_id=str(action.id),
            title=snapshot.get("title"),
            action_type=action.action_type,
            provider=action.provider,
            gpu_type=action.gpu_type,
            estimated_savings_usd=action.estimated_savings_usd or 0.0,
        )
        if not baseline:
            items.append(RealizedSavingsItem(**common, status="no_baseline"))
            continue

        applied_on = date.fromisoformat(baseline["applied_on"])
        base = float(baseline["daily_cost_usd"])
        last_day = min(today - timedelta(days=1), applied_on + timedelta(days=WINDOW_DAYS))
        after = _daily_costs(
            db, team_id, baseline["provider"], baseline["gpu_type"], applied_on + timedelta(days=1), last_day
        )
        costs = [after[d] for d in sorted(after)][:WINDOW_DAYS]
        realized = _saving(base, costs)
        if len(costs) < MEASURING_DAYS:
            status = "measuring"
        else:
            status = "realized" if realized > 0 else "no_saving"
        items.append(
            RealizedSavingsItem(
                **common,
                applied_on=applied_on,
                baseline_daily_cost_usd=base,
                actual_daily_cost_usd=round(sum(costs) / len(costs), 2) if costs else None,
                days_observed=len(costs),
                realized_savings_usd=realized,
                realized_7d_usd=_saving(base, costs[:7]) if len(costs) >= 7 else None,
                realized_30d_usd=_saving(base, costs[:30]) if len(costs) >= 30 else None,
                status=status,
            )
        )
    return RealizedSavingsResponse(
        total_realized_usd=round(sum(i.realized_savings_usd for i in items), 2),
        items=items,
    )
