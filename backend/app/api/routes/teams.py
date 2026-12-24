"""Team endpoints."""

import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, List
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, status
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.auth.confirmed_email import require_confirmed_email
from app.auth.deps import get_current_active_user
from app.core.audit import record_audit_event
from app.core.db import get_db
from app.core.plan_enforcement import check_team_limit, require_plan_for_team
from app.core.plans import PlanTier
from app.core.tenant import require_team_access
from app.crud import team as crud_team
from app.crud import team_member as crud_team_member
from app.crud import user as crud_user
from app.services.api_keys import keys_with_creator, rotate
from app.services.team_data import deleted_teams_of, erase_at, has_live_subscription, restore_team, write_export
from app.services.team_names import check_team_name, team_owner_ids
from app.models.deleted_teams import INCLUDE_DELETED
from app.models.team import Team as TeamModel
from app.models.user import User
from app.schemas.team import DeletedTeam, Team, TeamCreate, TeamUpdate, TeamBudgetUpdate
from app.schemas.team_member import (
    TeamMemberCreate,
    TeamMemberUpdate,
    TeamMemberListItem,
    TeamMemberResponse,
)
from app.schemas.audit import AuditLogResponse
from app.models.audit_log import AuditLog
from app.models.team_member import TeamMember, TeamRole
from app.models.team_api_key import SCOPE_INGEST, TeamAPIKey
from app.models.team_invite import TeamInvite, generate_invite_token, hash_invite_token
from app.schemas.team_api_key import (
    TeamAPIKeyCreate,
    TeamAPIKeyResponse,
    TeamAPIKeyCreateResponse,
)
from app.schemas.team_invite import (
    TeamInviteCreate,
    TeamInviteCreateResponse,
    TeamInviteResponse,
)

router = APIRouter()


@router.get("/", response_model=List[Team], summary="List all teams")
def list_teams(
    db: Session = Depends(get_db),
    skip: int = 0,
    limit: int = 100,
    current_user: User = Depends(get_current_active_user),
) -> Any:
    """
    Retrieve teams.
    """
    query = (
        db.query(crud_team.model)
        .join(crud_team_member.model, crud_team_member.model.team_id == crud_team.model.id)
        .filter(crud_team_member.model.user_id == current_user.id)
    )
    only_team = getattr(current_user, "session_team", None)
    if only_team is not None:  # a session opened by one team's identity provider sees that team only
        query = query.filter(crud_team.model.id == only_team)
    teams = query.offset(skip).limit(limit).all()
    return teams


@router.get("/deleted", response_model=List[DeletedTeam], summary="Teams you deleted and can still get back")
def list_deleted_teams(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
) -> Any:
    return [
        DeletedTeam(id=team.id, name=team.name, deleted_at=team.deleted_at, erase_at=erase_at(team))
        for team in deleted_teams_of(db, current_user.id)
        if getattr(current_user, "session_team", None) in (None, team.id)
    ]


@router.post(
    "/",
    response_model=Team,
    status_code=status.HTTP_201_CREATED,
    summary="Create a new team",
)
def create_team(
    *,
    db: Session = Depends(get_db),
    team_in: TeamCreate,
    current_user: User = Depends(get_current_active_user),
) -> Any:
    """
    Create new team.
    """
    check_team_name(db, current_user.id, team_in.name)
    team = crud_team.create(db, obj_in=team_in)
    # Add creator as owner
    membership = crud_team_member.create(
        db,
        obj_in=TeamMemberCreate(team_id=team.id, user_id=current_user.id, role=TeamRole.OWNER),
    )
    record_audit_event(
        db,
        team_id=team.id,
        actor_type="user",
        actor_id=str(current_user.id),
        action="team_created",
        metadata={"team_name": team.name},
    )
    return team


@router.get("/{team_id}", response_model=Team, summary="Get a team by ID")
def read_team(
    *,
    db: Session = Depends(get_db),
    team_id: UUID,
    current_user: User = Depends(get_current_active_user),
) -> Any:
    """
    Get team by ID.
    """
    require_team_access(db, user=current_user, team_id=team_id)
    team = crud_team.get(db, id=team_id)
    if not team:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Team not found")
    return team


@router.put("/{team_id}", response_model=Team, summary="Update team details")
def update_team(
    *,
    db: Session = Depends(get_db),
    team_id: UUID,
    team_in: TeamUpdate,
    current_user: User = Depends(get_current_active_user),
) -> Any:
    """
    Update a team.
    """
    require_team_access(
        db,
        user=current_user,
        team_id=team_id,
        allowed_roles=[TeamRole.OWNER, TeamRole.ADMIN],
    )
    team = crud_team.get(db, id=team_id)
    if not team:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Team not found")
    if team_in.name is not None and team_in.name.strip().casefold() != team.name.casefold():
        for owner_id in team_owner_ids(db, team_id):
            check_team_name(db, owner_id, team_in.name, exclude_team_id=team_id)
    team = crud_team.update(db, db_obj=team, obj_in=team_in)
    return team


@router.put("/{team_id}/budget", response_model=Team, summary="Update team budget limit")
def update_team_budget(
    *,
    db: Session = Depends(get_db),
    team_id: UUID,
    payload: TeamBudgetUpdate,
    current_user: User = Depends(get_current_active_user),
) -> Any:
    """
    Update team monthly budget.
    """
    require_team_access(
        db,
        user=current_user,
        team_id=team_id,
        allowed_roles=[TeamRole.OWNER, TeamRole.ADMIN],
    )
    team = crud_team.get(db, id=team_id)
    if not team:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Team not found")
    team = crud_team.update(db, db_obj=team, obj_in={"monthly_budget_usd": payload.monthly_budget_usd})
    record_audit_event(
        db,
        team_id=team_id,
        actor_type="user",
        actor_id=str(current_user.id),
        action="team_budget_changed",
        metadata={"monthly_budget_usd": str(payload.monthly_budget_usd)},
    )
    db.refresh(team)
    return team


@router.delete("/{team_id}", status_code=status.HTTP_204_NO_CONTENT, summary="Delete a team")
def delete_team(
    *,
    db: Session = Depends(get_db),
    team_id: UUID,
    current_user: User = Depends(get_current_active_user),
) -> None:
    """
    Delete a team. Access stops at once; an owner can undo it for 30 days, then it is erased.
    """
    require_team_access(db, user=current_user, team_id=team_id, allowed_roles=[TeamRole.OWNER])
    team = db.query(TeamModel).filter(TeamModel.id == team_id).with_for_update().first()
    if not team:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Team not found")
    if team.platform_role:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="This team belongs to Heliox itself")
    if has_live_subscription(db, team_id):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This team has a paid subscription. Cancel it under Billing first, so you aren't charged again.",
        )
    team.deleted_at = datetime.now(timezone.utc)
    record_audit_event(db, team_id=team_id, actor_type="user", actor_id=str(current_user.id), action="team_deleted")


def _require_owner(db: Session, user: User, team_id: UUID) -> None:
    """Like require_team_access for owners, for deleted teams too."""
    if getattr(user, "session_team", None) not in (None, team_id):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="This session is for another team")
    owner = (
        db.query(TeamMember.id)
        .execution_options(**INCLUDE_DELETED)
        .filter(TeamMember.team_id == team_id, TeamMember.user_id == user.id, TeamMember.role == TeamRole.OWNER)
        .first()
    )
    if owner is None:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only an owner of this team can do this")


@router.post("/{team_id}/restore", response_model=Team, summary="Undo the deletion of a team")
def restore_deleted_team(
    team_id: UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
) -> Any:
    _require_owner(db, current_user, team_id)
    team = restore_team(db, team_id, current_user.id)
    if team is None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="This team isn't deleted")
    record_audit_event(db, team_id=team_id, actor_type="user", actor_id=str(current_user.id), action="team_restored")
    return team


@router.get("/{team_id}/export", response_class=FileResponse, summary="Download everything stored for a team")
def export_team(
    team_id: UUID,
    background: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
) -> Any:
    """A zip with one JSON-lines file per table, without passwords, keys and tokens."""
    _require_owner(db, current_user, team_id)
    record_audit_event(db, team_id=team_id, actor_type="user", actor_id=str(current_user.id), action="team_exported")
    with tempfile.NamedTemporaryFile(prefix="heliox-export-", suffix=".zip", delete=False) as file:
        background.add_task(Path(file.name).unlink, missing_ok=True)
        try:
            write_export(db, team_id, file)
        except Exception:
            Path(file.name).unlink(missing_ok=True)
            raise
    name = f"heliox-export-{datetime.now(timezone.utc):%Y-%m-%d}.zip"
    return FileResponse(file.name, media_type="application/zip", filename=name, background=background)


@router.put(
    "/{team_id}/members/{member_id}",
    response_model=TeamMemberResponse,
    summary="Update a team member role",
)
def update_team_member(
    team_id: UUID,
    member_id: UUID,
    payload: TeamMemberUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
) -> Any:
    acting = require_team_access(
        db,
        user=current_user,
        team_id=team_id,
        allowed_roles=[TeamRole.OWNER, TeamRole.ADMIN],
    )
    membership = crud_team_member.get_by_team(db, id=member_id, team_id=team_id)
    if not membership:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Team member not found")
    touches_owner = TeamRole.OWNER in (membership.role, payload.role)
    if touches_owner and acting.role != TeamRole.OWNER:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Only an owner can grant or change the owner role"
        )
    if membership.role == TeamRole.OWNER and payload.role != TeamRole.OWNER:
        _keep_an_owner(db, team_id=team_id, leaving=membership)
    updated = crud_team_member.update(db, db_obj=membership, obj_in=payload)
    record_audit_event(
        db,
        team_id=team_id,
        actor_type="user",
        actor_id=str(current_user.id),
        action="member_role_changed",
        metadata={"member_id": str(member_id), "role": payload.role.value},
    )
    return updated


def _keep_an_owner(db: Session, *, team_id: UUID, leaving: TeamMember) -> None:
    """Refuse a change that would leave the team with no owner."""
    # Lock the owner rows first (PostgreSQL; SQLite ignores it), so two owners removing each other at
    # the same moment cannot both see "one other owner left" and leave the team with none.
    owners = (
        db.query(TeamMember)
        .filter(TeamMember.team_id == team_id, TeamMember.role == TeamRole.OWNER)
        .with_for_update()
        .all()
    )
    if not any(owner.id != leaving.id for owner in owners):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A team must keep at least one owner. Make someone else an owner first.",
        )


@router.get(
    "/{team_id}/members",
    response_model=List[TeamMemberListItem],
    summary="List team members",
)
def list_team_members(
    team_id: UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
) -> Any:
    require_team_access(
        db,
        user=current_user,
        team_id=team_id,
        allowed_roles=[TeamRole.OWNER, TeamRole.ADMIN],
    )
    rows = (
        db.query(TeamMember, User.email, User.full_name)
        .join(User, User.id == TeamMember.user_id)
        .filter(TeamMember.team_id == team_id)
        .order_by(TeamMember.created_at, TeamMember.id)
        .all()
    )
    return [
        TeamMemberListItem(
            id=member.id,
            user_id=member.user_id,
            email=email,
            full_name=full_name,
            is_you=member.user_id == current_user.id,
            role=member.role,
            created_at=member.created_at,
        )
        for member, email, full_name in rows
    ]


@router.delete(
    "/{team_id}/members/{member_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Remove a member from a team",
)
def remove_team_member(
    team_id: UUID,
    member_id: UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
) -> None:
    acting = require_team_access(
        db,
        user=current_user,
        team_id=team_id,
        allowed_roles=[TeamRole.OWNER, TeamRole.ADMIN],
    )
    membership = crud_team_member.get_by_team(db, id=member_id, team_id=team_id)
    if not membership:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Team member not found")
    if membership.role == TeamRole.OWNER:
        if acting.role != TeamRole.OWNER:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only an owner can remove an owner")
        _keep_an_owner(db, team_id=team_id, leaving=membership)
    removed_user_id = str(membership.user_id)
    db.delete(membership)
    db.commit()
    record_audit_event(
        db,
        team_id=team_id,
        actor_type="user",
        actor_id=str(current_user.id),
        action="member_removed",
        metadata={"member_id": str(member_id), "member_user_id": removed_user_id},
    )


@router.get(
    "/{team_id}/audit-logs",
    response_model=List[AuditLogResponse],
    summary="List team audit logs",
)
def list_audit_logs(
    team_id: UUID,
    actions: str | None = None,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
) -> Any:
    require_team_access(
        db,
        user=current_user,
        team_id=team_id,
        allowed_roles=[TeamRole.OWNER, TeamRole.ADMIN],
    )
    query = db.query(AuditLog).filter(AuditLog.team_id == team_id)
    if actions:
        action_list = [a.strip() for a in actions.split(",") if a.strip()]
        query = query.filter(AuditLog.action.in_(action_list))
    logs = query.order_by(AuditLog.created_at.desc(), AuditLog.id).offset(offset).limit(limit).all()

    def ids(actor_type: str) -> set[UUID]:
        found = set()
        for log in logs:
            if log.actor_type == actor_type and log.actor_id:
                try:
                    found.add(UUID(log.actor_id))
                except ValueError:  # free text in the table: one odd entry must not hide the whole log
                    continue
        return found

    names = {str(i): email for i, email in db.query(User.id, User.email).filter(User.id.in_(ids("user")))}
    keys = db.query(TeamAPIKey.id, TeamAPIKey.key_name).filter(
        TeamAPIKey.team_id == team_id, TeamAPIKey.id.in_(ids("api_key"))
    )
    names |= {str(i): f"API key {name}" for i, name in keys}
    return [
        AuditLogResponse.model_validate(log).model_copy(update={"actor_name": names.get(log.actor_id)}) for log in logs
    ]


@router.post(
    "/{team_id}/api-keys",
    response_model=TeamAPIKeyCreateResponse,
    summary="Create a team API key",
)
def create_team_api_key(
    team_id: UUID,
    payload: TeamAPIKeyCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
) -> Any:
    """
    Create API key for a team (owner/admin only).
    """
    require_team_access(
        db,
        user=current_user,
        team_id=team_id,
        allowed_roles=[TeamRole.OWNER, TeamRole.ADMIN],
    )
    require_confirmed_email(db, current_user)
    if payload.team_id != team_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="team_id in path must match payload.team_id",
        )

    active_keys = db.query(TeamAPIKey).filter(
        TeamAPIKey.team_id == team_id,
        TeamAPIKey.is_active == True,
        TeamAPIKey.scope == payload.scope,
    )
    if payload.scope == SCOPE_INGEST:
        # Ingest-only keys are on every plan so free teams can run the agent/SDK
        check_team_limit(db, team_id, "max_ingest_keys", active_keys.count())
    else:
        # Enforce: full-access API keys require Growth plan or above
        require_plan_for_team(db, team_id, PlanTier.GROWTH, PlanTier.ENTERPRISE)
        check_team_limit(db, team_id, "max_api_keys", active_keys.count())

    raw_key = TeamAPIKey.generate_key()
    key_hash = TeamAPIKey.hash_key(raw_key)
    new_key = TeamAPIKey(
        team_id=team_id,
        key_name=payload.key_name,
        key_hash=key_hash,
        is_active=True,
        scope=payload.scope,
        expires_at=(
            datetime.now(timezone.utc) + timedelta(days=payload.expires_in_days) if payload.expires_in_days else None
        ),
        created_by_user_id=current_user.id,
    )
    db.add(new_key)
    db.commit()
    db.refresh(new_key)
    record_audit_event(
        db,
        team_id=team_id,
        actor_type="user",
        actor_id=str(current_user.id),
        action="api_key_created",
        metadata={"key_name": payload.key_name, "scope": new_key.scope},
    )
    return TeamAPIKeyCreateResponse(
        id=new_key.id,
        team_id=team_id,
        key_name=new_key.key_name,
        api_key=raw_key,
        is_active=new_key.is_active,
        scope=new_key.scope,
        expires_at=new_key.expires_at,
        created_at=new_key.created_at,
    )


@router.get(
    "/{team_id}/api-keys",
    response_model=List[TeamAPIKeyResponse],
    summary="List team API keys",
)
def list_team_api_keys(
    team_id: UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
) -> Any:
    require_team_access(
        db,
        user=current_user,
        team_id=team_id,
        allowed_roles=[TeamRole.OWNER, TeamRole.ADMIN],
    )
    answer = []
    for key, email, creator_left in keys_with_creator(db, team_id):
        item = TeamAPIKeyResponse.model_validate(key)
        item.created_by, item.creator_left = email, creator_left
        answer.append(item)
    return answer


@router.delete(
    "/{team_id}/api-keys/{key_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a team API key",
)
def revoke_team_api_key(
    team_id: UUID,
    key_id: UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
) -> None:
    require_team_access(
        db,
        user=current_user,
        team_id=team_id,
        allowed_roles=[TeamRole.OWNER, TeamRole.ADMIN],
    )
    key = db.query(TeamAPIKey).filter(TeamAPIKey.id == key_id, TeamAPIKey.team_id == team_id).first()
    if not key:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="API key not found")
    key.is_active = False
    db.commit()
    record_audit_event(
        db,
        team_id=team_id,
        actor_type="user",
        actor_id=str(current_user.id),
        action="api_key_revoked",
        metadata={"key_id": str(key_id)},
    )


# --- Team Invites ---

INVITE_EXPIRY_DAYS = 7


@router.post(
    "/{team_id}/invites",
    response_model=TeamInviteCreateResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a team invite link",
)
def create_team_invite(
    team_id: UUID,
    payload: TeamInviteCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
) -> Any:
    """
    Create a team invite (owner/admin only). Returns invite link for sharing.
    """
    acting = require_team_access(
        db,
        user=current_user,
        team_id=team_id,
        allowed_roles=[TeamRole.OWNER, TeamRole.ADMIN],
    )
    if payload.role == TeamRole.OWNER and acting.role != TeamRole.OWNER:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only an owner can invite an owner")
    require_confirmed_email(db, current_user)
    team = crud_team.get(db, id=team_id)
    if not team:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Team not found")
    existing_member = crud_team_member.get_by_team_and_user(db, team_id=team_id, user_id=current_user.id)
    if not existing_member:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Not a team member")
    invited_user = crud_user.get_by_email(db, email=payload.email)
    if invited_user:
        existing = crud_team_member.get_by_team_and_user(db, team_id=team_id, user_id=invited_user.id)
        if existing:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="User is already a member of this team",
            )
    now = datetime.now(timezone.utc)
    pending = (
        db.query(TeamInvite)
        .filter(
            TeamInvite.team_id == team_id,
            TeamInvite.email == payload.email.lower(),
            TeamInvite.accepted_at.is_(None),
            TeamInvite.expires_at > now,
        )
        .first()
    )
    if pending:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="A pending invite already exists for this email",
        )
    token = generate_invite_token()
    expires_at = datetime.now(timezone.utc) + timedelta(days=INVITE_EXPIRY_DAYS)
    invite = TeamInvite(
        team_id=team_id,
        email=payload.email.lower(),
        role=payload.role.value,
        token_hash=hash_invite_token(token),
        invited_by_user_id=current_user.id,
        expires_at=expires_at,
    )
    db.add(invite)
    db.commit()
    db.refresh(invite)
    from app.core.config import get_settings

    fe_url = get_settings().FRONTEND_URL.rstrip("/")
    invite_link = f"{fe_url}/invite/{token}"
    record_audit_event(
        db,
        team_id=team_id,
        actor_type="user",
        actor_id=str(current_user.id),
        action="invite_created",
        metadata={"invite_email": payload.email.lower(), "role": payload.role.value},
    )
    return TeamInviteCreateResponse(
        id=invite.id,
        team_id=invite.team_id,
        email=invite.email,
        role=invite.role,
        expires_at=invite.expires_at,
        invite_link=invite_link,
        created_at=invite.created_at,
    )


@router.get(
    "/{team_id}/invites",
    response_model=List[TeamInviteResponse],
    summary="List team invites",
)
def list_team_invites(
    team_id: UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
) -> Any:
    """List pending invites for a team (owner/admin only)."""
    require_team_access(
        db,
        user=current_user,
        team_id=team_id,
        allowed_roles=[TeamRole.OWNER, TeamRole.ADMIN],
    )

    now = datetime.now(timezone.utc)
    invites = (
        db.query(TeamInvite)
        .filter(
            TeamInvite.team_id == team_id,
            TeamInvite.accepted_at.is_(None),
            TeamInvite.expires_at > now,
        )
        .order_by(TeamInvite.created_at.desc())
        .all()
    )
    return [
        TeamInviteResponse(
            id=i.id,
            team_id=i.team_id,
            email=i.email,
            role=i.role,
            invited_by_user_id=i.invited_by_user_id,
            expires_at=i.expires_at,
            accepted_at=i.accepted_at,
            created_at=i.created_at,
        )
        for i in invites
    ]


@router.delete(
    "/{team_id}/invites/{invite_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a team invite",
)
def revoke_team_invite(
    team_id: UUID,
    invite_id: UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
) -> None:
    """Revoke a pending invite (owner/admin only)."""
    require_team_access(
        db,
        user=current_user,
        team_id=team_id,
        allowed_roles=[TeamRole.OWNER, TeamRole.ADMIN],
    )
    invite = db.query(TeamInvite).filter(TeamInvite.id == invite_id, TeamInvite.team_id == team_id).first()
    if not invite:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Invite not found")
    if invite.accepted_at:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invite already accepted")
    db.delete(invite)
    db.commit()
    record_audit_event(
        db,
        team_id=team_id,
        actor_type="user",
        actor_id=str(current_user.id),
        action="invite_revoked",
        metadata={"invite_id": str(invite_id), "email": invite.email},
    )


@router.post(
    "/{team_id}/api-keys/{key_id}/rotate",
    response_model=TeamAPIKeyCreateResponse,
    summary="Rotate a team API key",
)
def rotate_team_api_key(
    team_id: UUID,
    key_id: UUID,
    payload: TeamAPIKeyCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
) -> Any:
    require_team_access(
        db,
        user=current_user,
        team_id=team_id,
        allowed_roles=[TeamRole.OWNER, TeamRole.ADMIN],
    )
    key = db.query(TeamAPIKey).filter(TeamAPIKey.id == key_id, TeamAPIKey.team_id == team_id).first()
    if not key:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="API key not found")
    if not key.is_active:  # rotating must not bring a revoked key back
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="This key is revoked. Create a new one.")
    new_key, raw_key = rotate(key, payload.key_name, current_user.id)
    db.add(new_key)
    db.commit()
    db.refresh(new_key)
    record_audit_event(
        db,
        team_id=team_id,
        actor_type="user",
        actor_id=str(current_user.id),
        action="api_key_rotated",
        metadata={"old_key_id": str(key_id), "new_key_id": str(new_key.id)},
    )
    return TeamAPIKeyCreateResponse(
        id=new_key.id,
        team_id=team_id,
        key_name=new_key.key_name,
        api_key=raw_key,
        is_active=new_key.is_active,
        scope=new_key.scope,
        expires_at=new_key.expires_at,
        created_at=new_key.created_at,
    )
