"""How much of the GPUs that a team paid for in advance does any work.

A reservation from a cloud bill (FOCUS) brings its own answer: the cloud marks each day's cost as used or unused.
For one that the team entered, each day's reserved GPU-hours are compared with what ran on that cloud and GPU:

- working: hours in which the GPUs were busy;
- idle: the machine was on, and the GPU did nothing;
- unused: no machine was running at all.

Machines that the agent reports come first. Without them, reported jobs count as working hours, and what is left
may be work that nobody reported, so it is shown but never alerted on. A day with neither says nothing.
"""

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from typing import Dict, List, Optional, Tuple
from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.gpu_names import card_in, is_gpu
from app.integrations.focus import Charges
from app.models.cost import UsageSnapshot
from app.models.gpu_reservation import GpuReservation, ReservationDay
from app.models.job import Job
from app.models.team import Team
from app.services.gpu_cost_attribution import _by_day_and_gpu, resource_key
from app.services.sample_data import clear_sample_data

ALERT_DAYS = 7
ALERT_MEASURED_DAYS = 5
ALERT_SHARE = 0.10
ALERT_USD = 50.0
ENDING_DAYS = 30

Key = Tuple[str, str]  # (provider, GPU)


@dataclass
class DayUse:
    date: date
    paid_usd: float
    working_usd: float = 0.0
    idle_usd: float = 0.0
    unused_usd: float = 0.0
    measured_by: Optional[str] = None  # bill, machines or jobs; None: nothing says whether it was used


@dataclass
class ReservationUse:
    reservation: GpuReservation
    days: List[DayUse] = field(default_factory=list)

    def total(self, name: str) -> float:
        return sum(getattr(day, name) for day in self.days)

    @property
    def measured(self) -> List[DayUse]:
        return [day for day in self.days if day.measured_by]

    @property
    def unused_share(self) -> Optional[float]:
        paid = sum(day.paid_usd for day in self.measured)
        return self.total("unused_usd") / paid if paid else None

    @property
    def measured_by(self) -> Optional[str]:
        sources = {day.measured_by for day in self.days}
        return next((s for s in ("bill", "machines", "jobs") if s in sources), None)


def today_utc() -> date:
    return datetime.now(timezone.utc).date()


def save_from_bill(db: Session, team_id: UUID, charges: Charges, before: date) -> None:
    """Store what a FOCUS bill says about prepaid GPUs, in the caller's transaction. Known days are replaced."""
    by_commitment: Dict[Tuple[str, str], list] = defaultdict(list)
    for charge in charges:
        if charge.commitment_id and charge.usage and charge.day < before:
            by_commitment[(charge.provider, charge.commitment_id[:500])].append(charge)
    if not by_commitment:
        return
    # As save_daily_costs: a team's imports save one after another
    db.query(Team.id).filter(Team.id == team_id).with_for_update(key_share=True).all()
    for (provider, external_id), found in sorted(by_commitment.items()):
        stored = db.query(GpuReservation).filter_by(team_id=team_id, provider=provider, external_id=external_id).first()
        name = next((c.commitment_name for c in found if c.commitment_name), None)
        # A line for unused time often doesn't name the GPU
        gpus = [c for c in found if is_gpu(c.gpu_type)]
        gpu_type = max(gpus, key=lambda c: c.cost).gpu_type if gpus else card_in(name)
        if stored is None:
            if gpu_type is None:
                continue  # prepaid CPUs or storage
            clear_sample_data(db, team_id)
            stored = GpuReservation(team_id=team_id, provider=provider, external_id=external_id, gpu_type=gpu_type)
            stored.name = (name or external_id.rstrip("/").split("/")[-1])[:200]
            db.add(stored)
            db.flush()
        elif name:
            stored.name = name[:200]
        days: Dict[date, List[Decimal]] = defaultdict(lambda: [Decimal(0), Decimal(0)])
        for charge in found:
            days[charge.day][charge.unused] += charge.cost
        known = {d.date: d for d in db.query(ReservationDay).filter_by(reservation_id=stored.id)}
        for day, (used, unused) in days.items():
            row = known.get(day)
            if row is None:
                row = ReservationDay(team_id=team_id, reservation_id=stored.id, date=day)
                db.add(row)
            row.used_usd, row.unused_usd = round(used, 2), round(unused, 2)
    db.flush()


def reservation_uses(db: Session, team_id: UUID, start: date, end: date) -> List[ReservationUse]:
    """Every reservation of the team, with its use on each day of [start, end] that it covers."""
    reservations = (
        db.query(GpuReservation)
        .filter(GpuReservation.team_id == team_id)
        .order_by(GpuReservation.starts_on, GpuReservation.created_at, GpuReservation.id)
        .all()
    )
    uses = {r.id: ReservationUse(r) for r in reservations}
    billed = db.query(ReservationDay).filter(
        ReservationDay.team_id == team_id, ReservationDay.date >= start, ReservationDay.date <= end
    )
    for row in billed.order_by(ReservationDay.date):
        used, unused = float(row.used_usd), float(row.unused_usd)
        uses[row.reservation_id].days.append(
            DayUse(row.date, used + unused, working_usd=used, unused_usd=unused, measured_by="bill")
        )
    entered = [r for r in reservations if r.external_id is None]
    if entered:
        _measure(db, team_id, entered, uses, start, end)
    return list(uses.values())


def _measure(
    db: Session, team_id: UUID, entered: List[GpuReservation], uses: Dict[UUID, ReservationUse], start: date, end: date
) -> None:
    wanted = {resource_key(r.provider, r.gpu_type) for r in entered}
    # Whether the agent has ever covered this GPU: only then does silence mean that no machine ran
    since = start - timedelta(days=60)
    hours = {"busy": UsageSnapshot.gpu_hours, "on": UsageSnapshot.allocated_gpu_hours}
    usage = _by_day_and_gpu(db, UsageSnapshot, hours, team_id, since, end)
    machines: Dict[Tuple[date, Key], Tuple[float, float]] = {}
    first_seen: Dict[Key, date] = {}
    reporting = set()  # (day, provider) on which any machine reported
    for day, provider, gpu_type, busy, on in db.execute(select(usage).order_by(usage.c.date)):
        if not on:
            continue
        key = (provider, gpu_type)
        machines[(day, key)] = (min(busy, on), on)
        first_seen.setdefault(key, day)
        reporting.add((day, provider))
    jobs = _job_hours(db, team_id, wanted - first_seen.keys(), start, end)

    day = start
    while day <= end:
        left: Dict[Key, List[float]] = {}  # hours not yet given to a reservation: [busy, on]
        for r in entered:
            if (r.starts_on and day < r.starts_on) or (r.ends_on and day > r.ends_on):
                continue
            key = resource_key(r.provider, r.gpu_type)
            reserved, price = (r.gpu_count or 0) * 24.0, float(r.usd_per_gpu_hour or 0)
            use = DayUse(day, reserved * price)
            uses[r.id].days.append(use)
            if key in first_seen:
                if day < first_seen[key] or (day, key[0]) not in reporting:
                    continue
                busy, on = left.setdefault(key, list(machines.get((day, key), (0.0, 0.0))))
                use.measured_by = "machines"
            elif (day, key) in jobs:
                busy, on = left.setdefault(key, [jobs[(day, key)]] * 2)
                use.measured_by = "jobs"
            else:
                continue
            taken = min(on, reserved)
            working = busy * taken / on if on else 0.0
            left[key] = [busy - working, on - taken]
            use.working_usd, use.idle_usd = working * price, (taken - working) * price
            use.unused_usd = (reserved - taken) * price
        day += timedelta(days=1)


def _job_hours(db: Session, team_id: UUID, keys: set, start: date, end: date) -> Dict[Tuple[date, Key], float]:
    """GPU-hours of reported jobs per day."""
    hours: Dict[Tuple[date, Key], float] = defaultdict(float)
    if not keys:
        return hours
    now = datetime.now(timezone.utc)
    first = datetime.combine(start, time(0), tzinfo=timezone.utc)
    last = datetime.combine(end + timedelta(days=1), time(0), tzinfo=timezone.utc)
    rows = select(Job.provider, Job.gpu_type, Job.gpu_count, Job.start_time, Job.end_time).where(
        Job.team_id == team_id, Job.start_time < last, or_(Job.end_time.is_(None), Job.end_time > first)
    )
    for provider, gpu_type, count, begun, ended in db.execute(rows):
        key = resource_key(provider, gpu_type)
        if key not in keys or begun is None:
            continue
        at, until = max(_aware(begun), first), min(_aware(ended) if ended else now, last)
        while at < until:
            midnight = datetime.combine(at.date() + timedelta(days=1), time(0), tzinfo=timezone.utc)
            stop = min(midnight, until)
            hours[(at.date(), key)] += (stop - at).total_seconds() / 3600 * (count or 1)
            at = stop
    return hours


def _aware(value: datetime) -> datetime:
    return value.astimezone(timezone.utc) if value.tzinfo else value.replace(tzinfo=timezone.utc)


def warnings(db: Session, team_id: UUID, today: Optional[date] = None) -> List[Tuple[GpuReservation, str, str]]:
    """What the team should hear about now, as (reservation, "unused" or "ending", text)."""
    today = today or today_utc()
    found = []
    for use in reservation_uses(db, team_id, today - timedelta(days=ALERT_DAYS), today - timedelta(days=1)):
        r = use.reservation
        what = f"{r.name} ({f'{r.gpu_count} x ' if r.gpu_count else ''}{r.gpu_type.upper()} on {r.provider})"
        told = r.unused_alerted_at and _aware(r.unused_alerted_at).date()
        if (
            use.measured_by in ("bill", "machines")
            and len(use.measured) >= ALERT_MEASURED_DAYS
            and (use.unused_share or 0) >= ALERT_SHARE
            and use.total("unused_usd") >= ALERT_USD
            and (told is None or (today - told).days >= ALERT_DAYS)
        ):
            share, dollars = use.unused_share or 0, use.total("unused_usd")
            found.append(
                (r, "unused", f"{what}: {share:.0%} unused in the last {ALERT_DAYS} days, ${dollars:,.0f} lost")
            )
        if r.ends_on and 0 <= (r.ends_on - today).days <= ENDING_DAYS and r.ending_alerted_for != r.ends_on:
            found.append(
                (r, "ending", f"{what}: ends on {r.ends_on:%b} {r.ends_on.day}. Renew it, resize it or let it go")
            )
    return found
