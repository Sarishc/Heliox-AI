"""Tests for budget guardrails."""

from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest

from app.api.routes.budgets import list_policies
from app.integrations.encryption import get_encryption
from app.models.alert_settings import AlertSettings
from app.models.budget import BudgetPolicy, BudgetEnvironment, BudgetEvent
from app.models.cost import CostSnapshot
from app.models.job import Job
from app.models.team import Team
from app.services.budget_guardrails import BudgetGuardrailsService
from app.services.slack_notifications import SlackNotificationService


def _api_key(team_id):
    return type("obj", (), {"team_id": team_id})()


def test_budget_tenant_isolation(db_session):
    team_a = Team(name="Team A")
    team_b = Team(name="Team B")
    db_session.add_all([team_a, team_b])
    db_session.commit()

    policy_a = BudgetPolicy(
        team_id=team_a.id,
        environment=BudgetEnvironment.prod,
        project=None,
        monthly_budget_usd=Decimal("1000.00"),
        alert_thresholds=[0.7],
        is_enabled=True,
    )
    policy_b = BudgetPolicy(
        team_id=team_b.id,
        environment=BudgetEnvironment.prod,
        project=None,
        monthly_budget_usd=Decimal("2000.00"),
        alert_thresholds=[0.7],
        is_enabled=True,
    )
    db_session.add_all([policy_a, policy_b])
    db_session.commit()

    result = list_policies(db=db_session, team_api_key=_api_key(team_a.id))
    assert len(result) == 1
    assert result[0].team_id == team_a.id


def test_budget_threshold_triggers_once_per_month(db_session, monkeypatch):
    team = Team(name="Budget Team")
    db_session.add(team)
    db_session.commit()

    policy = BudgetPolicy(
        team_id=team.id,
        environment=BudgetEnvironment.prod,
        project=None,
        monthly_budget_usd=Decimal("500.00"),
        alert_thresholds=[0.7],
        is_enabled=True,
    )
    db_session.add(policy)
    webhook_url = "https://hooks.slack.com/services/team-a"
    db_session.add(
        AlertSettings(
            team_id=team.id,
            enable_slack=True,
            slack_webhook_encrypted=get_encryption().encrypt_string(webhook_url),
        )
    )
    db_session.commit()

    today = date(2026, 1, 7)
    for i in range(7):
        db_session.add(
            CostSnapshot(
                team_id=team.id,
                date=today - timedelta(days=i),
                provider="aws",
                gpu_type="a100",
                cost_usd=Decimal("100.00"),
            )
        )
        db_session.add(
            Job(
                job_id=f"job-{i}",
                team_id=team.id,
                model_name="bert",
                provider="aws",
                gpu_type="a100",
                environment="prod",
                start_time=today - timedelta(days=i),
                status="completed",
            )
        )
    db_session.commit()

    sent = []

    async def fake_send(self, blocks, text):
        sent.append(self.webhook_url)
        return True

    monkeypatch.setattr(SlackNotificationService, "_send_slack_message", fake_send)

    service = BudgetGuardrailsService(db_session)
    service.evaluate_policy(policy, as_of=today, send_alerts=True)
    service.evaluate_policy(policy, as_of=today, send_alerts=True)

    events = db_session.query(BudgetEvent).filter(BudgetEvent.budget_policy_id == policy.id).all()
    assert len(events) == 1
    assert sent == ["https://hooks.slack.com/services/team-a"]


def test_budget_predicted_breach_date(db_session):
    team = Team(name="Forecast Budget")
    db_session.add(team)
    db_session.commit()

    policy = BudgetPolicy(
        team_id=team.id,
        environment=BudgetEnvironment.prod,
        project=None,
        monthly_budget_usd=Decimal("1500.00"),
        alert_thresholds=[0.7],
        is_enabled=True,
    )
    db_session.add(policy)
    db_session.commit()

    today = date(2026, 1, 7)
    for i in range(7):
        day = today - timedelta(days=i)
        db_session.add(
            CostSnapshot(
                team_id=team.id,
                date=day,
                provider="aws",
                gpu_type="a100",
                cost_usd=Decimal("100.00"),
            )
        )
        db_session.add(
            Job(
                job_id=f"job-forecast-{i}",
                team_id=team.id,
                model_name="bert",
                provider="aws",
                gpu_type="a100",
                environment="prod",
                start_time=day,
                status="completed",
            )
        )
    db_session.commit()

    service = BudgetGuardrailsService(db_session)
    evaluation = service.evaluate_policy(policy, as_of=today)
    assert evaluation.forecasted_eom_spend > float(policy.monthly_budget_usd)
    assert evaluation.predicted_breach_date is not None


def test_scoped_budget_is_priced_by_gpu_type(db_session):
    """HLX-026: a scoped budget uses each GPU type's own cost, not an average over the day.

    Hand calculation, 2026-01-07: A100 costs $300 for 10 busy hours, all of it in prod; H100
    costs $100 for 10 busy hours, all of it in dev. Prod spend is therefore $300 (and dev $100).
    Pooling the hours (the old behaviour) would give 50% of $400 = $200 for each.
    """
    from app.models.cost import UsageSnapshot

    team = Team(name="GPU Priced Budget")
    db_session.add(team)
    db_session.commit()
    day = date(2026, 1, 7)
    for gpu, cost, env in (("a100", "300.00", "prod"), ("h100", "100.00", "dev")):
        db_session.add(CostSnapshot(team_id=team.id, date=day, provider="aws", gpu_type=gpu, cost_usd=Decimal(cost)))
        db_session.add(
            UsageSnapshot(
                team_id=team.id,
                date=day,
                provider="aws",
                gpu_type=gpu,
                environment=env,
                project="p",
                gpu_hours=Decimal("10"),
            )
        )
    prod = BudgetPolicy(
        team_id=team.id,
        environment=BudgetEnvironment.prod,
        monthly_budget_usd=Decimal("1000.00"),
        alert_thresholds=[0.5],
        is_enabled=True,
    )
    dev = BudgetPolicy(
        team_id=team.id,
        environment=BudgetEnvironment.dev,
        monthly_budget_usd=Decimal("1000.00"),
        alert_thresholds=[0.5],
        is_enabled=True,
    )
    db_session.add_all([prod, dev])
    db_session.commit()

    service = BudgetGuardrailsService(db_session)
    assert service.evaluate_policy(prod, as_of=day).mtd_spend == 300.0
    assert service.evaluate_policy(dev, as_of=day).mtd_spend == 100.0


def test_scoped_budget_ignores_gpu_types_used_only_outside_the_scope(db_session):
    """An H100 used only in dev costs a prod budget nothing, even when prod has jobs that day."""
    from app.models.cost import UsageSnapshot

    team = Team(name="Out Of Scope GPU")
    db_session.add(team)
    db_session.commit()
    day = date(2026, 1, 7)
    for gpu, cost, env in (("a100", "300.00", "prod"), ("h100", "100.00", "dev")):
        db_session.add(CostSnapshot(team_id=team.id, date=day, provider="aws", gpu_type=gpu, cost_usd=Decimal(cost)))
        db_session.add(
            UsageSnapshot(
                team_id=team.id,
                date=day,
                provider="aws",
                gpu_type=gpu,
                environment=env,
                project="p",
                gpu_hours=Decimal("10"),
            )
        )
    for i, env in enumerate(("prod", "dev")):
        db_session.add(
            Job(
                job_id=f"oos-{i}",
                team_id=team.id,
                model_name="bert",
                provider="aws",
                gpu_type="a100",
                environment=env,
                start_time=day,
                status="completed",
            )
        )
    prod = BudgetPolicy(
        team_id=team.id,
        environment=BudgetEnvironment.prod,
        monthly_budget_usd=Decimal("1000.00"),
        alert_thresholds=[0.5],
        is_enabled=True,
    )
    db_session.add(prod)
    db_session.commit()

    assert BudgetGuardrailsService(db_session).evaluate_policy(prod, as_of=day).mtd_spend == 300.0


def test_scoped_budget_splits_one_gpu_type_by_its_own_hours_and_matches_case(db_session):
    """4 of an A100's 10 hours are in prod: 40% of that A100 cost; key case differences do not matter."""
    from app.models.cost import UsageSnapshot

    team = Team(name="Partial Share")
    db_session.add(team)
    db_session.commit()
    day = date(2026, 1, 7)
    db_session.add(CostSnapshot(team_id=team.id, date=day, provider="AWS", gpu_type="A100", cost_usd=Decimal("200.00")))
    for env, hours in (("prod", "4"), ("dev", "6")):
        db_session.add(
            UsageSnapshot(
                team_id=team.id,
                date=day,
                provider="aws",
                gpu_type="a100",
                environment=env,
                project="p",
                gpu_hours=Decimal(hours),
            )
        )
    prod = BudgetPolicy(
        team_id=team.id,
        environment=BudgetEnvironment.prod,
        monthly_budget_usd=Decimal("1000.00"),
        alert_thresholds=[0.5],
        is_enabled=True,
    )
    db_session.add(prod)
    db_session.commit()

    assert BudgetGuardrailsService(db_session).evaluate_policy(prod, as_of=day).mtd_spend == 80.0


def test_month_end_forecast_covers_today_and_only_the_budgets_share(db_session):
    """
    By hand: the team spends $100 a day, a quarter of it on "search", billed through 14 January.
    On the 15th, search has spent 14 x 25 = $350. The 17 days from the 15th to the 31st add 17 x 25.
    """
    team = Team(name="Shared Month")
    db_session.add(team)
    db_session.commit()
    for i in range(1, 29):
        day = date(2026, 1, 15) - timedelta(days=i)
        db_session.add(
            CostSnapshot(team_id=team.id, date=day, provider="aws", gpu_type="a100", cost_usd=Decimal("100"))
        )
        for project, hours in (("search", 5), ("ads", 15)):
            start = datetime(day.year, day.month, day.day, 1)
            db_session.add(
                Job(
                    job_id=f"{project}-{i}",
                    team_id=team.id,
                    model_name=project,
                    project=project,
                    environment="prod",
                    provider="aws",
                    gpu_type="a100",
                    start_time=start,
                    end_time=start + timedelta(hours=hours),
                    status="completed",
                )
            )
    scoped = BudgetPolicy(
        team_id=team.id, environment="prod", project="search", monthly_budget_usd=Decimal("600"), is_enabled=True
    )
    whole = BudgetPolicy(team_id=team.id, environment="prod", monthly_budget_usd=Decimal("5000"), is_enabled=True)
    db_session.add_all([scoped, whole])
    db_session.commit()

    service = BudgetGuardrailsService(db_session)
    search = service.evaluate_policy(scoped, as_of=date(2026, 1, 15))
    assert search.mtd_spend == pytest.approx(350)
    assert search.forecasted_eom_spend == pytest.approx(31 * 25)
    assert search.predicted_breach_date == date(2026, 1, 24)  # 24 x 25 = 600
    team_wide = service.evaluate_policy(whole, as_of=date(2026, 1, 15))
    assert team_wide.forecasted_eom_spend == pytest.approx(3100) and team_wide.predicted_breach_date is None
