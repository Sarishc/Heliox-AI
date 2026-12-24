"""Deleted teams are out of reach everywhere (HLX-108).

A team is found through one of the models below: by a member's session, an API key, an invite, a
share link, or a background job's list of connections, budgets and alerts. Every ORM query for one
of them leaves out deleted teams, so new code is covered without having to remember it. Only
restoring, exporting and erasing look at deleted teams; they pass ``INCLUDE_DELETED``.

Core statements and ORM updates and deletes are not filtered.
"""

from functools import lru_cache
from typing import Any

from sqlalchemy import event, select
from sqlalchemy.orm import ORMExecuteState, Session, with_loader_criteria

INCLUDE_DELETED = {"include_deleted_teams": True}


@lru_cache(maxsize=1)
def _criteria() -> tuple:
    from app.integrations.models import IntegrationConnection
    from app.models.alert_settings import AlertSettings
    from app.models.budget import BudgetPolicy
    from app.models.reporting import ReportShareLink
    from app.models.team import Team
    from app.models.team_api_key import TeamAPIKey
    from app.models.team_invite import TeamInvite
    from app.models.team_member import TeamMember

    teams = Team.__table__
    deleted = select(teams.c.id).where(teams.c.deleted_at.isnot(None))
    owned: tuple[Any, ...] = (
        TeamMember,
        TeamAPIKey,
        TeamInvite,
        ReportShareLink,
        IntegrationConnection,
        AlertSettings,
        BudgetPolicy,
    )
    return (
        with_loader_criteria(Team, Team.deleted_at.is_(None), include_aliases=True),
        *(with_loader_criteria(model, model.team_id.not_in(deleted), include_aliases=True) for model in owned),
    )


@event.listens_for(Session, "do_orm_execute")
def _leave_out_deleted_teams(state: ORMExecuteState) -> None:
    if (
        state.is_select
        and state.is_orm_statement
        and not state.is_column_load  # refreshing a row that was already found
        and not state.is_relationship_load
        and not state.execution_options.get("include_deleted_teams")
    ):
        state.statement = state.statement.options(*_criteria())
