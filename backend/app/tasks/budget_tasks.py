"""Celery tasks for budget guardrails."""

from app.celery_app import celery_app
from app.core.db import SessionLocal
from app.core.single_run import single_run
from app.models.budget import BudgetPolicy
from app.models.team import Team
from app.services.budget_guardrails import BudgetGuardrailsService


@celery_app.task(name="app.tasks.budget_tasks.budget_guardrails_tick")
@single_run("budget_guardrails_tick")
def budget_guardrails_tick() -> None:
    db = SessionLocal()
    try:
        policies = (
            db.query(BudgetPolicy)
            .join(Team, Team.id == BudgetPolicy.team_id)
            .filter(BudgetPolicy.is_enabled.is_(True), Team.sample_data_loaded_at.is_(None))
            .all()
        )
        service = BudgetGuardrailsService(db)
        for policy in policies:
            service.evaluate_policy(policy, send_alerts=True)
    finally:
        db.close()
