"""How a cost connector's answers get into cost_snapshots: every day counted once, recent days corrected.

Several connections can add to one snapshot row, so a sync adds its amounts instead of setting them. Cloud
bills also keep changing for a day or two after a day ends. Each sync therefore remembers what it added for
the latest days; the next one asks for those days again and adds only the difference.

The costs, what was remembered and how far the connection has got are saved in one transaction: a worker
that dies cannot leave days that the next sync would add again.
"""

from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from typing import Any, Callable, Dict, Optional
from uuid import UUID

from sqlalchemy.orm import Session

from app.models.cost import CostSnapshot
from app.models.team import Team
from app.services.sample_data import clear_sample_data

INITIAL_SYNC_DAYS = 30
CORRECTED_DAYS = 3  # how many finished days are asked for again

DailyCosts = Dict[tuple[date, str], Decimal]  # (day, gpu_type) -> dollars


def _today() -> date:
    return datetime.now(timezone.utc).date()


def imported_until(end: date) -> datetime:
    """When a sync that imported everything before `end` counts as done: now, but not on a later day than `end`."""
    return min(datetime.now(timezone.utc), datetime.combine(end, time.max, tzinfo=timezone.utc))


@dataclass
class SyncProgress:
    """How far a connection's earlier syncs got."""

    last_successful_sync_at: Optional[datetime] = None
    remembered: Optional[Dict[str, Any]] = None  # "recent" in the metrics of the latest sync that has it
    # Called before the costs are committed, in the same transaction, to save the metrics and the progress
    save: Callable[[Session, Dict[str, Any]], None] = lambda db, metrics: None
    recent: DailyCosts = field(init=False, default_factory=dict)
    recent_from: Optional[date] = field(init=False, default=None)

    def __post_init__(self) -> None:
        if self.remembered:
            self.recent_from = date.fromisoformat(self.remembered["from"])
            self.recent = {
                (date.fromisoformat(day), gpu_type): Decimal(cost) for day, gpu_type, cost in self.remembered["costs"]
            }

    @property
    def first_new_day(self) -> date:
        last = self.last_successful_sync_at
        if last is None:
            return _today() - timedelta(days=INITIAL_SYNC_DAYS)
        # PostgreSQL answers in the session's time zone; SQLite drops the zone of a UTC value
        return (last.astimezone(timezone.utc) if last.tzinfo else last).date()

    def window(self) -> Optional[tuple[date, date]]:
        """
        The whole UTC days to ask for, as (first day, day after the last one).

        Today is left out, as it is not finished. None: no day has finished since the last sync.
        """
        today, start = _today(), self.first_new_day
        if start >= today:
            return None
        return (min(start, self.recent_from) if self.recent_from else start), today

    def is_correction(self, day: date) -> bool:
        return self.recent_from is not None and self.recent_from <= day < self.first_new_day

    def up_to_date(self) -> Dict[str, Any]:
        """Sync metrics when there was no finished day left to import."""
        today = _today().isoformat()
        return {
            "records_fetched": 0,
            "records_saved": 0,
            "records_skipped": 0,
            "errors": [],
            "up_to_date": True,
            "date_range": {"start": today, "end": today},
            "recent": self.remembered,
        }


def save_daily_costs(
    db: Session,
    progress: SyncProgress,
    *,
    team_id: UUID,
    provider: str,
    window: tuple[date, date],
    costs: DailyCosts,
    metrics: Dict[str, Any],
) -> Dict[str, Any]:
    """Add the costs of a window to the team's snapshots, commit, and return the metrics with what to remember."""
    start, end = window
    # The team's syncs save one after another: two connections may add to the same row, or both create it
    db.query(Team.id).filter(Team.id == team_id).with_for_update(key_share=True).all()
    if costs:
        clear_sample_data(db, team_id)
    costs = {key: cost.quantize(Decimal("0.01")) for key, cost in costs.items()}  # as the column stores them
    for day, gpu_type in sorted(costs.keys() | progress.recent.keys()):
        now = costs.get((day, gpu_type), Decimal(0))
        difference = now - progress.recent.get((day, gpu_type), Decimal(0))
        if not difference:
            continue
        existing = (
            db.query(CostSnapshot)
            .filter(
                CostSnapshot.team_id == team_id,
                CostSnapshot.date == day,
                CostSnapshot.provider == provider,
                CostSnapshot.gpu_type == gpu_type,
            )
            .with_for_update()  # an upload may be writing it
            .first()
        )
        if existing:
            # An upload may have replaced the amount meanwhile: a correction must not push it below zero
            existing.cost_usd = max(existing.cost_usd + difference, min(now, Decimal(0)))
            existing.updated_at = datetime.now(timezone.utc)
        elif now:
            db.add(CostSnapshot(team_id=team_id, date=day, provider=provider, gpu_type=gpu_type, cost_usd=now))

    keep_from = max(start, end - timedelta(days=CORRECTED_DAYS))
    metrics = {
        **metrics,
        "date_range": {"start": start.isoformat(), "end": end.isoformat()},
        "recent": {
            "from": keep_from.isoformat(),
            "costs": [[d.isoformat(), gpu, str(cost)] for (d, gpu), cost in sorted(costs.items()) if d >= keep_from],
        },
    }
    progress.save(db, metrics)
    db.commit()
    return metrics
