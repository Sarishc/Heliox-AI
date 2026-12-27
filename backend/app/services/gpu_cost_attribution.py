"""
GPU cost attribution and idle waste: the one place these numbers are computed.

The analytics routes, reports, recommendations, the optimizer, the assistant, scoped
budgets, the finance breakdown and experiments all call this module, so the
dashboard, exports, alerts and chat can't disagree.

Attribution
    Each day's spend for a (provider, gpu_type) is split between models by the
    job GPU-seconds (seconds run x GPUs) that overlap that day on the same
    provider and GPU type.
    Jobs spanning midnight are split across days. Spend with no matching jobs
    is "unattributed", so models + unattributed always equals total spend.
    A job that doesn't report its GPU count counts as one GPU, and one that shares
    its GPUs counts for its part of them.
    Between projects, spend that no job explains is split by the GPU-hours that the
    agent measured per project, such as a Kubernetes namespace.

Idle waste
    For each (day, provider, gpu_type): idle = cost x (1 - busy / allocated),
    where busy and allocated GPU-hours come from the agent. Spend with no
    allocated hours is "unmeasured", not idle: billing data alone says nothing
    about utilization.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple
from uuid import UUID

from sqlalchemy import Float, Row, and_, case, cast, func, literal_column, or_, select
from sqlalchemy.orm import Session

from app.core.gpu_names import canonical_gpu
from app.models.cost import CostSnapshot, UsageSnapshot
from app.models.job import Job

METHOD = "gpu-cost-attribution/2026-12-21"

Key = Tuple[date, str, str]  # (day, provider, gpu_type)


# In SQL, trim() alone removes only spaces. Written into the query, so that GROUP BY sees equal expressions
WHITESPACE = literal_column("' \t\n\r'")


def _norm(value: Optional[str]) -> str:
    return (value or "").lower().strip()


def resource_key(provider: Optional[str], gpu_type: Optional[str]) -> Tuple[str, str]:
    """What spend, usage and jobs are matched on: the provider, and one name per GPU type."""
    return _norm(provider), canonical_gpu(gpu_type)


def _naive_utc(dt: datetime) -> datetime:
    if dt.tzinfo is not None:
        return dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def _daily_costs(db: Session, team_id: UUID, start: date, end: date) -> Dict[Key, float]:
    daily = _by_day_and_gpu(db, CostSnapshot, {"cost": CostSnapshot.cost_usd}, team_id, start, end)
    return {(day, provider, gpu_type): cost for day, provider, gpu_type, cost in db.execute(select(daily))}


def jobs_between(db: Session, team_id: UUID, start: date, end: date) -> List[Row]:
    """The team's jobs that ran at any time in [start, end]: only the columns used here, as there can be many."""
    return (
        db.query(
            Job.id,
            Job.job_id,
            Job.model_name,
            Job.provider,
            Job.gpu_type,
            Job.project,
            Job.environment,
            Job.job_type,
            Job.start_time,
            Job.end_time,
            (func.coalesce(Job.gpu_count, 1) * func.coalesce(Job.gpu_share, 1.0)).label("gpus"),
        )
        .filter(
            Job.team_id == team_id,
            Job.start_time.isnot(None),
            Job.start_time < datetime.combine(end + timedelta(days=1), time.min),
            or_(Job.end_time.is_(None), Job.end_time > datetime.combine(start, time.min)),
        )
        .all()
    )


def seconds_by_day(start: datetime, end: datetime) -> Iterator[Tuple[date, float]]:
    """Split a naive-UTC run between the days it spans."""
    day_start = datetime.combine(start.date(), time.min)
    while day_start < end:
        day_end = day_start + timedelta(days=1)
        overlap = (min(end, day_end) - max(start, day_start)).total_seconds()
        if overlap > 0:
            yield day_start.date(), overlap
        day_start = day_end


def job_hours_by_day(
    db: Session, team_id: UUID, start: date, end: date, now: Optional[datetime] = None
) -> Iterator[Tuple[Key, Row, float]]:
    """GPU-hours of each job on each day in [start, end], counted as cost attribution counts them."""
    now = _naive_utc(now or datetime.now(timezone.utc))
    window_start = datetime.combine(start, time.min)
    window_end = datetime.combine(end + timedelta(days=1), time.min)
    for job in jobs_between(db, team_id, start, end):
        job_start = max(_naive_utc(job.start_time), window_start)
        # Still-running jobs count up to now
        job_end = min(_naive_utc(job.end_time) if job.end_time else now, window_end)
        for day, seconds in seconds_by_day(job_start, job_end):
            yield (day, *resource_key(job.provider, job.gpu_type)), job, seconds * job.gpus / 3600


# ── Attribution ────────────────────────────────────────────────────────────────


@dataclass
class ModelCost:
    model_name: str
    cost_usd: float = 0.0
    job_count: int = 0
    gpu_hours: float = 0.0


@dataclass
class ProjectCost:
    project: Optional[str]  # None: jobs that name no project
    cost_usd: float = 0.0
    job_count: int = 0
    gpu_hours: float = 0.0


@dataclass
class CostShare:
    name: Any
    cost_usd: float = 0.0
    job_count: int = 0
    gpu_hours: float = 0.0


@dataclass
class CostAttribution:
    models: List[ModelCost]
    unattributed_usd: float
    total_usd: float

    @property
    def total_gpu_hours(self) -> float:
        return sum(m.gpu_hours for m in self.models)


def attribute_cost_by_model(
    db: Session, team_id: UUID, start: date, end: date, now: Optional[datetime] = None
) -> CostAttribution:
    """Split spend in [start, end] between models; see the module docstring."""
    models, unattributed, total = _attribute(db, team_id, start, end, lambda job: job.model_name, ModelCost, now)
    ordered = sorted(models, key=lambda m: (-m.cost_usd, m.model_name))
    return CostAttribution(models=ordered, unattributed_usd=unattributed, total_usd=total)


def attribute_cost_by_project(
    db: Session, team_id: UUID, start: date, end: date, now: Optional[datetime] = None
) -> List[ProjectCost]:
    """The same split between the projects that jobs or the agent name, most expensive first."""
    projects, _, _ = _attribute(
        db,
        team_id,
        start,
        end,
        lambda job: (job.project or "").strip() or None,
        ProjectCost,
        now,
        measured=_measured_project_hours(db, team_id, start, end),
    )
    return sorted(projects, key=lambda p: (-p.cost_usd, p.project or ""))


def attribute_cost_by(
    db: Session, team_id: UUID, start: date, end: date, name_of: Callable[[Row], Any], now: Optional[datetime] = None
) -> Dict[Any, CostShare]:
    """The same split between whatever `name_of` calls a job, such as its own id."""
    shares, _, _ = _attribute(db, team_id, start, end, name_of, CostShare, now)
    return {share.name: share for share in shares}


def _measured_project_hours(
    db: Session, team_id: UUID, start: date, end: date
) -> Dict[Key, Dict[Optional[str], float]]:
    """GPU-hours the agent saw each project hold; None is what no project held."""
    rows = (
        db.query(
            UsageSnapshot.date,
            UsageSnapshot.provider,
            UsageSnapshot.gpu_type,
            UsageSnapshot.project,
            func.sum(UsageSnapshot.allocated_gpu_hours),
        )
        .filter(UsageSnapshot.team_id == team_id, UsageSnapshot.date >= start, UsageSnapshot.date <= end)
        .group_by(UsageSnapshot.date, UsageSnapshot.provider, UsageSnapshot.gpu_type, UsageSnapshot.project)
    )
    found: Dict[Key, Dict[Optional[str], float]] = defaultdict(lambda: defaultdict(float))
    for day, provider, gpu_type, project, hours in rows:
        # Ingestion stores a missing project as "unknown"
        name = None if _norm(project) in ("", "unknown") else project.strip()
        found[(day, *resource_key(provider, gpu_type))][name] += float(hours or 0)
    return found


def _attribute(
    db: Session,
    team_id: UUID,
    start: date,
    end: date,
    name_of: Callable,
    share: Callable,
    now,
    measured: Optional[Dict[Key, Dict[Optional[str], float]]] = None,
) -> tuple:
    """One `share` for each name jobs have, the spend that no job explains, and all spend."""
    now = _naive_utc(now or datetime.now(timezone.utc))
    window_start = datetime.combine(start, time.min)
    window_end = datetime.combine(end + timedelta(days=1), time.min)

    costs = _daily_costs(db, team_id, start, end)
    shares: Dict[Optional[str], Any] = {}
    seconds: Dict[Key, Dict[Optional[str], float]] = defaultdict(lambda: defaultdict(float))
    for job in jobs_between(db, team_id, start, end):
        job_start = max(_naive_utc(job.start_time), window_start)
        # Still-running jobs count up to now
        job_end = min(_naive_utc(job.end_time) if job.end_time else now, window_end)
        if job_end < job_start:
            continue
        # A zero-length job is still listed, with no GPU-seconds to attribute
        name = name_of(job)
        entry = shares.setdefault(name, share(name))
        entry.job_count += 1
        entry.gpu_hours += (job_end - job_start).total_seconds() * job.gpus / 3600

        for day, overlap in seconds_by_day(job_start, job_end):
            seconds[(day, *resource_key(job.provider, job.gpu_type))][name] += overlap * job.gpus

    unattributed = 0.0
    for key, cost in costs.items():
        by_name = seconds.get(key)
        total_seconds = sum(by_name.values()) if by_name else 0.0
        if total_seconds <= 0:
            held = (measured or {}).get(key, {})
            total_hours = sum(held.values())
            explained = 0.0
            for name, hours in held.items():
                if name is not None and hours > 0:
                    entry = shares.setdefault(name, share(name))
                    entry.cost_usd += cost * hours / total_hours
                    entry.gpu_hours += hours
                    explained += cost * hours / total_hours
            unattributed += cost - explained
            continue
        for name, name_seconds in by_name.items():
            shares[name].cost_usd += cost * name_seconds / total_seconds
    return list(shares.values()), unattributed, sum(costs.values())


# ── Idle waste ─────────────────────────────────────────────────────────────────


@dataclass
class GpuGroupUsage:
    """Window totals for one (provider, gpu_type)."""

    provider: str
    gpu_type: str
    cost_usd: float = 0.0
    measured_cost_usd: float = 0.0
    busy_hours: float = 0.0
    allocated_hours: float = 0.0
    idle_waste_usd: float = 0.0
    days: int = 0  # days with spend
    measured_days: int = 0  # days with spend and agent data

    @property
    def utilization(self) -> Optional[float]:
        """Busy / allocated over measured days; None when the agent never reported."""
        if self.allocated_hours <= 0:
            return None
        return min(self.busy_hours / self.allocated_hours, 1.0)


@dataclass
class IdleWaste:
    groups: List[GpuGroupUsage] = field(default_factory=list)

    @property
    def idle_waste_usd(self) -> float:
        return sum(g.idle_waste_usd for g in self.groups)

    @property
    def total_cost_usd(self) -> float:
        return sum(g.cost_usd for g in self.groups)

    @property
    def measured_cost_usd(self) -> float:
        return sum(g.measured_cost_usd for g in self.groups)

    @property
    def unmeasured_cost_usd(self) -> float:
        return self.total_cost_usd - self.measured_cost_usd

    @property
    def busy_hours(self) -> float:
        return sum(g.busy_hours for g in self.groups)

    @property
    def allocated_hours(self) -> float:
        return sum(g.allocated_hours for g in self.groups)

    @property
    def coverage(self) -> float:
        """Share of spend we have utilization data for."""
        total = self.total_cost_usd
        return self.measured_cost_usd / total if total > 0 else 0.0


def _by_day_and_gpu(db: Session, model, metrics: Dict[str, Any], team_id: Optional[UUID], start: date, end: date):
    """Daily totals per provider and GPU type, by the names in `resource_key`."""
    raw = select(model.date, model.provider, model.gpu_type, *(func.sum(m).label(n) for n, m in metrics.items()))
    raw = raw.where(model.date >= start, model.date <= end)
    if team_id is not None:
        raw = raw.where(model.team_id == team_id)
    # Summed by the stored names first: the index answers that, and leaves few rows to rename
    daily = raw.group_by(model.date, model.provider, model.gpu_type).subquery()
    provider: Any
    gpu_type: Any
    provider, gpu_type = (func.lower(func.trim(name, WHITESPACE)) for name in (daily.c.provider, daily.c.gpu_type))
    names = select(model.gpu_type).where(model.date >= start, model.date <= end).distinct()
    if team_id is not None:
        names = names.where(model.team_id == team_id)
    stored = [name for name in db.scalars(names) if name]
    renamed = {name: canonical_gpu(name) for name in stored if canonical_gpu(name) != name.lower().strip()}
    if renamed:
        # Written into the query for the same reason as WHITESPACE. The names come from canonical_gpu: a-z, 0-9, "-"
        whens: List[Any] = [
            (daily.c.gpu_type == name, literal_column(f"'{gpu}'")) for name, gpu in sorted(renamed.items())
        ]
        gpu_type = case(*whens, else_=gpu_type)
    return (
        select(
            daily.c.date,
            provider.label("provider"),
            gpu_type.label("gpu_type"),
            *(cast(func.sum(daily.c[name]), Float).label(name) for name in metrics),
        )
        .group_by(daily.c.date, provider, gpu_type)
        .subquery()
    )


def measure_idle_waste(db: Session, team_id: Optional[UUID], start: date, end: date) -> IdleWaste:
    """Idle waste per (provider, gpu_type) over [start, end]; see the module docstring."""
    hours = {"busy": UsageSnapshot.gpu_hours, "allocated": UsageSnapshot.allocated_gpu_hours}
    spend = _by_day_and_gpu(db, CostSnapshot, {"cost": CostSnapshot.cost_usd}, team_id, start, end)
    usage = _by_day_and_gpu(db, UsageSnapshot, hours, team_id, start, end)

    measured = usage.c.allocated > 0
    busy = case((usage.c.busy > usage.c.allocated, usage.c.allocated), else_=usage.c.busy)

    def if_measured(value):
        return func.sum(case((measured, value), else_=0.0))

    stmt = (
        select(
            spend.c.provider,
            spend.c.gpu_type,
            func.sum(spend.c.cost).label("cost_usd"),
            if_measured(spend.c.cost).label("measured_cost_usd"),
            if_measured(busy).label("busy_hours"),
            if_measured(usage.c.allocated).label("allocated_hours"),
            if_measured(spend.c.cost * (1 - busy / usage.c.allocated)).label("idle_waste_usd"),
            func.count().label("days"),
            func.count(case((measured, 1))).label("measured_days"),
        )
        .outerjoin(
            usage,
            and_(*(spend.c[name] == usage.c[name] for name in ("date", "provider", "gpu_type"))),
        )
        .group_by(spend.c.provider, spend.c.gpu_type)
    )
    groups = [GpuGroupUsage(**row) for row in db.execute(stmt).mappings()]
    return IdleWaste(groups=sorted(groups, key=lambda g: (-g.cost_usd, g.provider, g.gpu_type)))
