"""Stop idle GPU workloads, once a person has approved it.

Who does what:
- the agent on each GPU machine reports how long all of the machine's GPUs have been idle;
- the controller in the cluster reports which workloads hold GPUs and where they run, picks up approved
  requests, scales the workload to zero (or back) and reports how that went;
- Heliox never reaches into a cluster. It only answers the controller.

A workload counts as idle only while every machine it runs on has a fresh report that says all GPUs are idle.
That is on purpose stricter than "this workload is idle": GPUs only stop costing money when their whole
machine can go. It is checked again when the controller asks, so work that began after the approval is safe.

Money counts as saved only from the moment the cluster says those machines are gone. A stopped workload on a
machine that stays on saves nothing.
"""

import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional
from uuid import UUID

from sqlalchemy import update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.auto_stop import OPEN, AutoStopSettings, GpuNode, GpuWorkload, StopRequest
from app.services.gpu_cost_attribution import measure_idle_waste, resource_key

logger = logging.getLogger(__name__)

FRESH = timedelta(minutes=5)  # agent and controller report every minute
PICKUP = timedelta(minutes=15)  # how long an approval holds without the controller acting on it
RETRY = timedelta(minutes=3)  # hand a command out again if no result came; scaling twice does no harm
ASK_AGAIN = timedelta(hours=24)  # after "keep it running"
SETTLED = timedelta(minutes=3)  # pods can linger in reports right after a stop
PRICE_DAYS = 14
CLOSE_AFTER = timedelta(days=30)
NOT_PICKED_UP = "The controller in the cluster did not respond."


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def aware(at: datetime) -> datetime:
    return at if at.tzinfo else at.replace(tzinfo=timezone.utc)  # SQLite


def get_settings_of(db: Session, team_id: UUID) -> AutoStopSettings:
    found = db.query(AutoStopSettings).filter(AutoStopSettings.team_id == team_id).first()
    return found or AutoStopSettings(team_id=team_id, enabled=False, idle_minutes=60)


def stored_settings(db: Session, team_id: UUID) -> AutoStopSettings:
    """The team's settings row, created if there is none."""
    settings = get_settings_of(db, team_id)
    if settings.id is None or settings not in db:
        try:
            with db.begin_nested():
                db.add(settings)
        except IntegrityError:  # someone else created it a moment ago
            settings = db.query(AutoStopSettings).filter(AutoStopSettings.team_id == team_id).one()
    return settings


# ── Reports from the cluster ───────────────────────────────────────────────────


def report_node(db: Session, team_id: UUID, report: Dict[str, Any], now: Optional[datetime] = None) -> None:
    key = {"team_id": team_id, "cluster": report["cluster"], "node": report["node"]}
    node = db.query(GpuNode).filter_by(**key).first()
    if node is None:
        node = GpuNode(**key)
        db.add(node)
    for name in ("provider", "gpu_type", "gpu_count", "idle_seconds"):
        setattr(node, name, report[name])
    node.reported_at = now or utcnow()


def report_workloads(
    db: Session,
    team_id: UUID,
    cluster: str,
    reported: Iterable[Dict[str, Any]],
    machines: Iterable[str],
    now: Optional[datetime] = None,
) -> None:
    """The controller's full list for its cluster replaces the last one. `machines` are all its nodes."""
    now = now or utcnow()
    stored_settings(db, team_id).controller_seen_at = now
    machines = set(machines)
    stored = {
        (w.namespace, w.kind, w.name): w for w in db.query(GpuWorkload).filter_by(team_id=team_id, cluster=cluster)
    }
    running = set()
    for item in reported:
        key = (item["namespace"], item["kind"], item["name"])
        workload = stored.pop(key, None)
        if workload is None:
            if key in running:
                continue
            workload = GpuWorkload(team_id=team_id, cluster=cluster, namespace=key[0], kind=key[1], name=key[2])
            db.add(workload)
        for name in ("uid", "replicas", "gpus", "nodes", "blocked"):
            setattr(workload, name, item[name])
        workload.reported_at = now
        running.add(key)
    for gone in stored.values():
        db.delete(gone)
    for request in db.query(StopRequest).filter_by(team_id=team_id, cluster=cluster, status="stopped"):
        settled = request.stopped_at is None or aware(request.stopped_at) < now - SETTLED
        if (request.namespace, request.kind, request.name) in running and settled:
            _move(request, "started", now, "Started again outside Heliox.")
            request.started_at = now
        elif request.released_at is None and machines.isdisjoint(request.nodes):
            request.released_at = now
    db.flush()


# ── Is it idle? ────────────────────────────────────────────────────────────────


class Fleet:
    """The team's machines, by cluster and name, with only reports that are still fresh."""

    def __init__(self, db: Session, team_id: UUID, now: datetime):
        self.nodes = {
            (node.cluster, node.node): node
            for node in db.query(GpuNode).filter(GpuNode.team_id == team_id)
            if aware(node.reported_at) >= now - FRESH
        }

    def of(self, workload: GpuWorkload) -> Optional[GpuNode]:
        return next(
            (self.nodes[(workload.cluster, n)] for n in workload.nodes if (workload.cluster, n) in self.nodes), None
        )

    def idle_seconds(self, workload: GpuWorkload) -> Optional[int]:
        """How long all of its machines have been idle; None if any is busy, silent or can't tell."""
        found = []
        for name in workload.nodes:
            node = self.nodes.get((workload.cluster, name))
            if node is None or not node.idle_seconds:
                return None
            found.append(node.idle_seconds)
        return min(found) if found else None

    def heard_since(self, workload: GpuWorkload, at: datetime) -> bool:
        nodes = [self.nodes.get((workload.cluster, name)) for name in workload.nodes]
        return all(node is not None and aware(node.reported_at) > aware(at) for node in nodes)


def _idle_since_asked(fleet: Fleet, workload: GpuWorkload, request: StopRequest) -> bool:
    """The same workload, idle without a break since Heliox asked: any work in between restarts the idle time."""
    return workload.uid == request.uid and (fleet.idle_seconds(workload) or 0) >= request.idle_seconds


def _fresh_workloads(db: Session, team_id: UUID, now: datetime) -> List[GpuWorkload]:
    found = db.query(GpuWorkload).filter(GpuWorkload.team_id == team_id)
    return [w for w in found if aware(w.reported_at) >= now - FRESH]


def _identity(item: Any) -> tuple:
    return (item.cluster, item.namespace, item.kind, item.name)


def _move(request: StopRequest, status: str, now: datetime, note: Optional[str] = None) -> None:
    request.status, request.changed_at, request.note = status, now, note


# ── Asking ─────────────────────────────────────────────────────────────────────


def gpu_hour_prices(db: Session, team_id: UUID, now: datetime) -> Dict[tuple, float]:
    """What the team paid per GPU-hour lately, from its bills and the agent's hours. Nothing is guessed."""
    today = now.date()
    groups = measure_idle_waste(db, team_id, today - timedelta(days=PRICE_DAYS), today - timedelta(days=1)).groups
    return {(g.provider, g.gpu_type): g.measured_cost_usd / g.allocated_hours for g in groups if g.allocated_hours > 0}


_COPIED = ("cluster", "namespace", "kind", "name", "uid", "replicas", "gpus", "nodes")


def tick(db: Session, team_id: UUID, now: Optional[datetime] = None) -> List[StopRequest]:
    """End requests that no longer apply and ask about workloads that are idle now. Returns the new requests."""
    now = now or utcnow()
    settings = get_settings_of(db, team_id)
    fleet = Fleet(db, team_id, now)
    workloads = {_identity(w): w for w in _fresh_workloads(db, team_id, now)}
    threshold = settings.idle_minutes * 60

    for request in db.query(StopRequest).filter(StopRequest.team_id == team_id, StopRequest.status.in_(OPEN)):
        if request.is_sample:
            continue
        waited = now - aware(request.changed_at)
        workload = workloads.get(_identity(request))
        if request.status == "pending":
            if not settings.enabled:
                _move(request, "expired", now, "Auto-stop was turned off.")
            elif workload is None or not _idle_since_asked(fleet, workload, request):
                _move(request, "expired", now, "No longer idle.")
        elif request.status in ("approved", "stopping") and waited > PICKUP:
            _move(request, "failed", now, NOT_PICKED_UP)
        elif request.status in ("start_approved", "starting") and waited > PICKUP:
            _move(request, "stopped", now, NOT_PICKED_UP)
        elif request.status == "stopped" and request.stopped_at and aware(request.stopped_at) < now - CLOSE_AFTER:
            _move(request, "closed", now, "Off for 30 days.")
    db.flush()
    if not settings.enabled:
        return []

    recent = (
        db.query(StopRequest)
        .filter(StopRequest.team_id == team_id)
        .filter(
            StopRequest.status.in_(OPEN)
            | ((StopRequest.status == "declined") & (StopRequest.changed_at > now - ASK_AGAIN))
        )
    )
    taken = {_identity(request) for request in recent}
    prices = gpu_hour_prices(db, team_id, now)
    asked = []
    for identity, workload in sorted(workloads.items()):
        idle = fleet.idle_seconds(workload)
        node = fleet.of(workload)
        if (
            workload.blocked
            or identity in taken
            or not idle
            or idle < threshold
            or node is None
            or not workload.replicas
        ):
            continue
        price = prices.get(resource_key(node.provider, node.gpu_type))
        request = StopRequest(
            team_id=team_id,
            **{name: getattr(workload, name) for name in _COPIED},
            provider=node.provider,
            gpu_type=node.gpu_type,
            idle_seconds=idle,
            hourly_usd=round(price * workload.gpus, 4) if price else None,
            status="pending",
            changed_at=now,
        )
        db.add(request)
        asked.append(request)
    db.flush()
    return asked


# ── Deciding ───────────────────────────────────────────────────────────────────

DECISIONS = {
    "approve": ("pending", "approved"),
    "decline": ("pending", "declined"),
    "start": ("stopped", "start_approved"),
}


def decide(
    db: Session, team_id: UUID, request_id: UUID, decision: str, user_id: Optional[UUID]
) -> Optional[StopRequest]:
    """Move a request on, if it is still where the person saw it. None if it is not."""
    before, after = DECISIONS[decision]
    now = utcnow()
    moved = db.execute(
        update(StopRequest)
        .where(StopRequest.id == request_id, StopRequest.team_id == team_id, StopRequest.status == before)
        .values(status=after, changed_at=now, decided_by_user_id=user_id, note=None)
        .execution_options(synchronize_session=False)
    )
    if not moved.rowcount:
        return None
    db.expire_all()
    request = db.query(StopRequest).filter(StopRequest.id == request_id).one()
    if request.is_sample:  # no cluster behind it: show what would happen
        if after == "approved":
            _move(request, "stopped", now)
            request.stopped_at = request.released_at = now
        elif after == "start_approved":
            _move(request, "started", now)
            request.started_at = now
        db.flush()
    return request


# ── Commands for the controller ────────────────────────────────────────────────


def take_commands(db: Session, team_id: UUID, cluster: str, now: Optional[datetime] = None) -> List[Dict[str, Any]]:
    """Approved work for this cluster. A stop goes out only if the workload is idle at this moment."""
    now = now or utcnow()
    fleet = Fleet(db, team_id, now)
    workloads = {_identity(w): w for w in _fresh_workloads(db, team_id, now)}
    commands = []
    waiting = (
        db.query(StopRequest)
        .filter(
            StopRequest.team_id == team_id,
            StopRequest.cluster == cluster,
            StopRequest.status.in_(("approved", "stopping", "start_approved", "starting")),
            StopRequest.is_sample.is_(False),
        )
        .order_by(StopRequest.changed_at)
        .with_for_update(skip_locked=True)
    )
    for request in waiting:
        if request.status in ("stopping", "starting") and aware(request.changed_at) > now - RETRY:
            continue
        if now - aware(request.changed_at) > PICKUP:
            continue  # tick ends it
        stop = request.status in ("approved", "stopping")
        if stop:
            workload = workloads.get(_identity(request))
            gone = workload is None and request.status == "stopping"  # stopped, but the result got lost
            if not gone and (workload is None or not _idle_since_asked(fleet, workload, request)):
                _move(request, "expired", now, "In use again before it was stopped, so it was left running.")
                continue
            if workload is not None and not fleet.heard_since(workload, request.changed_at):
                continue  # work may have begun just before the approval: wait for the machines' next report
        if request.status in ("approved", "start_approved"):
            _move(request, "stopping" if stop else "starting", now)
        commands.append(
            {
                "id": str(request.id),
                "action": "stop" if stop else "start",
                **{name: getattr(request, name) for name in ("namespace", "kind", "name", "uid", "replicas")},
            }
        )
    db.flush()
    return commands


def record_result(db: Session, team_id: UUID, request_id: UUID, action: str, ok: bool, message: Optional[str]) -> bool:
    """How a command went. A late result still counts, as it says what the cluster really did."""
    now = utcnow()
    query = db.query(StopRequest).filter(StopRequest.id == request_id, StopRequest.team_id == team_id)
    request = query.with_for_update().first()
    expected = {"stop": ("stopping", "failed"), "start": ("starting", "stopped")}[action]
    if request is None or request.status not in expected:
        return False
    note = None if ok else (message or "").strip()[:300] or "The cluster refused."
    if action == "start":
        _move(request, "started" if ok else "stopped", now, note)
        request.started_at = now if ok else None
    elif not ok:
        _move(request, "failed", now, note)
    else:
        if request.status == "failed" and _has_open(db, request):
            return False
        _move(request, "stopped", now)
        request.stopped_at = now
    db.flush()
    return True


def _has_open(db: Session, request: StopRequest) -> bool:
    same = db.query(StopRequest.id).filter(
        StopRequest.team_id == request.team_id,
        StopRequest.cluster == request.cluster,
        StopRequest.namespace == request.namespace,
        StopRequest.kind == request.kind,
        StopRequest.name == request.name,
        StopRequest.status.in_(OPEN),
    )
    return same.first() is not None


def saved_usd(request: StopRequest, now: Optional[datetime] = None) -> Optional[float]:
    """What its GPUs would have cost since their machines were removed, for at most 30 days."""
    if request.released_at is None or request.hourly_usd is None:
        return None
    end = aware(request.started_at) if request.started_at else (now or utcnow())
    gone = min(end - aware(request.released_at), CLOSE_AFTER)
    return max(gone.total_seconds(), 0) / 3600 * request.hourly_usd
