"""Onboarding endpoints for self-serve setup."""

from datetime import timedelta
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, status
from sqlalchemy import and_, func, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth.confirmed_email import require_confirmed_email
from app.auth.deps import get_current_active_user
from app.auth.team_resolution import select_session_team
from app.core.audit import record_audit_event
from app.core.db import get_db
from app.core.plan_enforcement import get_team_plan
from app.core.plans import PlanTier
from app.crud import team as crud_team
from app.crud import team_member as crud_team_member
from app.models.cost import CostSnapshot, UsageSnapshot
from app.models.team import Team
from app.models.user import User
from app.models.team_api_key import SCOPE_FULL, SCOPE_INGEST, TeamAPIKey
from app.models.team_member import TeamMember, TeamRole
from app.integrations.models import IntegrationConnection
from app.services.webhook_secrets import is_webhook_configured
from app.services.sample_data import has_sample_data
from app.services.team_names import check_team_name
from app.schemas.onboarding import (
    OnboardingRequest,
    OnboardingResponse,
    OnboardingStatusResponse,
)
from app.schemas.team import TeamCreate
from app.schemas.team_member import TeamMemberCreate

router = APIRouter()


def _data_received(db: Session, team_id) -> dict:
    """
    When the team's first and latest cost/usage rows arrived, and how many cost days exist.

    A large team has hundreds of thousands of usage rows, so only those of its first day and last week are
    read. The agent reports the current day, so these are the first and the latest to arrive.
    """
    if has_sample_data(db, team_id):  # sample and real data never share a team
        return {}
    usage = db.query(func.min(UsageSnapshot.date), func.max(UsageSnapshot.date))
    first_day, last_day = usage.filter(UsageSnapshot.team_id == team_id).one()
    arrived = [(CostSnapshot, CostSnapshot.team_id == team_id)]
    if first_day is not None:
        edges = or_(UsageSnapshot.date == first_day, UsageSnapshot.date > last_day - timedelta(days=7))
        arrived.append((UsageSnapshot, and_(UsageSnapshot.team_id == team_id, edges)))
    first, last = None, None
    for model, rows in arrived:
        lo, hi = db.query(func.min(model.created_at), func.max(model.updated_at)).filter(rows).one()
        if lo is not None and (first is None or lo < first):
            first = lo
        if hi is not None and (last is None or hi > last):
            last = hi
    cost_days = (
        db.query(func.count(func.distinct(CostSnapshot.date))).filter(CostSnapshot.team_id == team_id).scalar() or 0
    )
    return {"has_data": first is not None, "first_data_at": first, "last_data_at": last, "cost_days": cost_days}


@router.get(
    "/status",
    response_model=OnboardingStatusResponse,
    summary="Get onboarding checklist state",
)
def get_onboarding_status(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
    x_team_id: str | None = Header(None, alias="X-Team-Id"),
) -> Any:
    """
    Derive onboarding progress from existing data. No new tables.
    Used by the wizard to show progress and skip completed steps.
    """
    team_id = select_session_team(db, current_user, x_team_id)
    membership = (
        db.query(TeamMember).filter(TeamMember.user_id == current_user.id, TeamMember.team_id == team_id).first()
        if team_id
        else None
    )
    if not membership:
        return OnboardingStatusResponse(
            has_team=False,
            has_api_key=False,
            has_integration=False,
            has_slack_webhook=False,
            can_manage=False,
            role="unknown",
        )

    can_manage = membership.role in (TeamRole.OWNER, TeamRole.ADMIN)
    team_id = membership.team_id

    has_api_key = (
        db.query(TeamAPIKey).filter(TeamAPIKey.team_id == team_id, TeamAPIKey.is_active == True).first() is not None
    )
    has_integration = (
        db.query(IntegrationConnection).filter(IntegrationConnection.team_id == team_id).first() is not None
    )
    has_slack = is_webhook_configured(db, team_id)

    return OnboardingStatusResponse(
        has_team=True,
        has_api_key=has_api_key,
        has_integration=has_integration,
        has_slack_webhook=has_slack,
        can_manage=can_manage,
        role=membership.role.value,
        **_data_received(db, team_id),
    )


@router.post(
    "/welcome",
    response_model=OnboardingResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create team + first API key",
)
def onboarding_welcome(
    payload: OnboardingRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
    x_team_id: str | None = Header(None, alias="X-Team-Id"),
) -> Any:
    team_id = select_session_team(db, current_user, x_team_id)
    membership = (
        db.query(TeamMember).filter(TeamMember.user_id == current_user.id, TeamMember.team_id == team_id).first()
        if team_id
        else None
    )
    require_confirmed_email(db, current_user)  # it creates an API key
    team_name = payload.team_name.strip()

    if membership:
        # Signup already created this user's team: finish setting it up instead of adding a
        # second team the session would never read from.
        if membership.role not in (TeamRole.OWNER, TeamRole.ADMIN):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only a team owner or admin can complete workspace setup",
            )
        # Lock the team row so two concurrent submissions (a double-click, a retry) cannot both
        # pass the "no key yet" check below and mint two keys.
        team = db.query(Team).filter(Team.id == membership.team_id).with_for_update().one()
        check_team_name(db, current_user.id, team_name, exclude_team_id=team.id)
    else:
        check_team_name(db, current_user.id, team_name)
        team = crud_team.create(db, obj_in=TeamCreate(name=team_name, monthly_budget_usd=None))
        crud_team_member.create(
            db,
            obj_in=TeamMemberCreate(team_id=team.id, user_id=current_user.id, role=TeamRole.OWNER),
        )

    # Full-access keys need a paid plan; every plan gets one ingest-only key for the agent/SDK
    scope = SCOPE_FULL if get_team_plan(db, team.id) in (PlanTier.GROWTH, PlanTier.ENTERPRISE) else SCOPE_INGEST
    active_keys = (
        db.query(TeamAPIKey)
        .filter(TeamAPIKey.team_id == team.id, TeamAPIKey.is_active == True, TeamAPIKey.scope == scope)
        .count()
    )
    if active_keys:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This workspace already has an API key. Create or rotate keys in Settings.",
        )

    team.name = team_name
    if payload.monthly_budget_usd is not None:
        team.monthly_budget_usd = payload.monthly_budget_usd
    raw_key = TeamAPIKey.generate_key()
    new_key = TeamAPIKey(
        team_id=team.id,
        key_name=payload.api_key_name,
        key_hash=TeamAPIKey.hash_key(raw_key),
        is_active=True,
        scope=scope,
        created_by_user_id=current_user.id,
    )
    db.add_all([team, new_key])
    try:
        db.commit()
    except IntegrityError:
        # A concurrent submission saved first (the team row is locked, so this is rare)
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Workspace setup was saved by another request. Reload the page.",
        )
    db.refresh(new_key)

    record_audit_event(
        db,
        team_id=team.id,
        actor_type="user",
        actor_id=str(current_user.id),
        action="team_onboarded",
        metadata={"team_name": team.name, "key_name": payload.api_key_name, "scope": scope},
    )

    return OnboardingResponse(
        team_id=str(team.id),
        api_key=raw_key,
        message="Welcome to Heliox! Save this API key now; it will not be shown again.",
    )
