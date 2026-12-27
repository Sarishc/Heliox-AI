"""Stop idle GPU workloads after a person approves it."""

from datetime import datetime, timedelta
from typing import Any, List, Literal, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.auth.rbac import is_team_admin, require_team_admin_or_api_key
from app.auth.team_resolution import TeamContext, verify_team_api_key_or_session
from app.core.audit import record_change
from app.core.db import get_db
from app.core.security import verify_team_api_key
from app.core.tenant import get_effective_team_id
from app.models.auto_stop import OPEN, GpuNode, StopRequest
from app.models.team_api_key import TeamAPIKey
from app.services import auto_stop
from app.services.sample_data import clear_sample_data, has_sample_data

router = APIRouter()
cluster_router = APIRouter()  # what the agent and the controller call, with an ingest key

HISTORY_DAYS = 90
CLUSTER = r"^[A-Za-z0-9][A-Za-z0-9 ._:/-]*$"
KUBERNETES_NAME = r"^[a-z0-9]([a-z0-9.-]*[a-z0-9])?$"


class SettingsIn(BaseModel):
    enabled: bool
    idle_minutes: int = Field(60, ge=15, le=1440, description="How long GPUs must be idle before Heliox asks")


class StopRequestOut(BaseModel):
    id: UUID
    cluster: str
    namespace: str
    kind: str
    name: str
    replicas: int
    gpus: int
    provider: str
    gpu_type: str
    idle_seconds: int
    hourly_usd: Optional[float] = Field(description="What its GPUs cost per hour; null if not known")
    status: str
    note: Optional[str]
    asked_at: datetime
    changed_at: datetime
    stopped_at: Optional[datetime]
    machines_removed: bool = Field(description="The cluster removed its machines, so they stopped costing money")
    saved_usd: Optional[float]


class AutoStopOut(BaseModel):
    can_manage: bool = Field(description="May this caller approve requests and change settings?")
    enabled: bool
    idle_minutes: int
    machines_reporting: int
    controller_seen_at: Optional[datetime]
    controller_connected: bool
    saved_usd: float = Field(description="Saved by requests of the last 90 days")
    requests: List[StopRequestOut]


def _out(request: StopRequest) -> StopRequestOut:
    saved = auto_stop.saved_usd(request)
    return StopRequestOut(
        id=request.id,
        cluster=request.cluster,
        namespace=request.namespace,
        kind=request.kind,
        name=request.name,
        replicas=request.replicas,
        gpus=request.gpus,
        provider=request.provider,
        gpu_type=request.gpu_type,
        idle_seconds=request.idle_seconds,
        hourly_usd=request.hourly_usd,
        status=request.status,
        note=request.note,
        asked_at=request.created_at,
        changed_at=request.changed_at,
        stopped_at=request.stopped_at,
        machines_removed=request.released_at is not None,
        saved_usd=None if saved is None else round(saved, 2),
    )


def _person(auth_ctx: TeamAPIKey | TeamContext) -> TeamContext:
    """Stopping something needs a person: a key in a script can't approve it."""
    if isinstance(auth_ctx, TeamAPIKey):
        raise HTTPException(status_code=403, detail="Sign in as a team admin to do this. API keys can't.")
    return auth_ctx


@router.get("", response_model=AutoStopOut, summary="Idle GPU workloads and requests to stop them")
def get_auto_stop(
    db: Session = Depends(get_db),
    auth_ctx: TeamAPIKey | TeamContext = Depends(verify_team_api_key_or_session),
) -> Any:
    team_id = get_effective_team_id(auth_ctx)
    now = auto_stop.utcnow()
    settings = auto_stop.get_settings_of(db, team_id)
    requests = (
        db.query(StopRequest)
        .filter(
            StopRequest.team_id == team_id,
            StopRequest.status.in_(OPEN) | (StopRequest.changed_at > now - timedelta(days=HISTORY_DAYS)),
        )
        .order_by(StopRequest.changed_at.desc())
        .limit(500)
        .all()
    )
    nodes = db.query(GpuNode).filter(GpuNode.team_id == team_id, GpuNode.reported_at > now - auto_stop.FRESH).count()
    seen = settings.controller_seen_at
    return AutoStopOut(
        can_manage=isinstance(auth_ctx, TeamContext) and is_team_admin(db, auth_ctx),
        enabled=settings.enabled or has_sample_data(db, team_id),
        idle_minutes=settings.idle_minutes,
        machines_reporting=nodes,
        controller_seen_at=seen,
        controller_connected=seen is not None and auto_stop.aware(seen) > now - auto_stop.FRESH,
        saved_usd=round(sum(auto_stop.saved_usd(r, now) or 0 for r in requests), 2),
        requests=[_out(r) for r in requests],
    )


@router.put("/settings", response_model=SettingsIn, summary="Turn auto-stop on or off (team admins)")
def set_settings(
    wanted: SettingsIn,
    db: Session = Depends(get_db),
    auth_ctx: TeamAPIKey | TeamContext = Depends(require_team_admin_or_api_key),
) -> Any:
    team_id = get_effective_team_id(_person(auth_ctx))
    settings = auto_stop.stored_settings(db, team_id)
    settings.enabled, settings.idle_minutes = wanted.enabled, wanted.idle_minutes
    db.commit()
    record_change(db, auth_ctx, "auto_stop_settings_changed", wanted.model_dump())
    return wanted


@router.post(
    "/requests/{request_id}/{decision}",
    response_model=StopRequestOut,
    summary="Approve, decline or start again (team admins)",
)
def decide(
    request_id: UUID,
    decision: Literal["approve", "decline", "start"],
    db: Session = Depends(get_db),
    auth_ctx: TeamAPIKey | TeamContext = Depends(require_team_admin_or_api_key),
) -> Any:
    person = _person(auth_ctx)
    team_id = get_effective_team_id(person)
    request = auto_stop.decide(db, team_id, request_id, decision, person.user_id)
    if request is None:
        known = db.query(StopRequest.id).filter(StopRequest.id == request_id, StopRequest.team_id == team_id).first()
        if known is None:
            raise HTTPException(status_code=404, detail="This request doesn't exist.")
        raise HTTPException(status_code=409, detail="This changed in the meantime. Reload to see where it stands.")
    out = _out(request)
    details = {"workload": f"{request.cluster}/{request.namespace}/{request.name}", "request_id": str(request_id)}
    db.commit()
    record_change(db, auth_ctx, f"auto_stop_{decision}", details)
    return out


# ── The cluster's side ─────────────────────────────────────────────────────────


class NodeIn(BaseModel):
    cluster: str = Field(..., max_length=100, pattern=CLUSTER)
    node: str = Field(..., max_length=253, pattern=KUBERNETES_NAME)
    provider: str = Field(..., min_length=1, max_length=100)
    gpu_type: str = Field(..., min_length=1, max_length=100)
    gpu_count: int = Field(..., ge=1, le=1000)
    idle_seconds: Optional[int] = Field(None, ge=0, le=31_536_000, description="null if any GPU can't be read")


@cluster_router.post("/gpu-node", summary="Report how long a machine's GPUs have been idle")
def report_node(
    report: NodeIn, db: Session = Depends(get_db), api_key: TeamAPIKey = Depends(verify_team_api_key)
) -> Any:
    team_id = get_effective_team_id(api_key)
    clear_sample_data(db, team_id)
    auto_stop.report_node(db, team_id, report.model_dump())
    db.commit()
    return {"status": "success"}


class WorkloadIn(BaseModel):
    namespace: str = Field(..., max_length=63, pattern=KUBERNETES_NAME)
    kind: str = Field(..., max_length=63, pattern=r"^[A-Za-z]+$")
    name: str = Field(..., max_length=253, pattern=KUBERNETES_NAME)
    uid: str = Field(..., min_length=1, max_length=64)
    replicas: int = Field(..., ge=0, le=10_000)
    gpus: int = Field(..., ge=1, le=100_000)
    nodes: List[str] = Field(..., min_length=1, max_length=5000)
    blocked: Optional[str] = Field(None, max_length=200, description="Why it can't be stopped")


class ResultIn(BaseModel):
    id: UUID
    action: Literal["stop", "start"]
    ok: bool
    message: Optional[str] = Field(None, max_length=1000)


class SyncIn(BaseModel):
    cluster: str = Field(..., max_length=100, pattern=CLUSTER)
    nodes: List[str] = Field(..., max_length=10_000, description="Every machine in the cluster")
    workloads: List[WorkloadIn] = Field(..., max_length=5000)
    results: List[ResultIn] = Field(default_factory=list, max_length=1000)


@cluster_router.post("/auto-stop/sync", summary="The controller's report; answers with approved work")
def sync(
    report: SyncIn, db: Session = Depends(get_db), api_key: TeamAPIKey = Depends(verify_team_api_key)
) -> Any:
    team_id = get_effective_team_id(api_key)
    clear_sample_data(db, team_id)
    for result in report.results:
        auto_stop.record_result(db, team_id, result.id, result.action, result.ok, result.message)
    workloads = [w.model_dump() for w in report.workloads]
    auto_stop.report_workloads(db, team_id, report.cluster, workloads, report.nodes)
    commands = auto_stop.take_commands(db, team_id, report.cluster)
    db.commit()
    return {"commands": commands}
