"""HLX-059: scoped budgets, the finance breakdown and experiments split a day's bill as cost by model does.

One day, worked by hand. A100 costs $300 and H100 $1,000:
- "big" trains on 4 A100s for 5 hours (20 GPU-hours), in prod;
- "small" and "tiny" each run on one A100 for 5 hours (5 GPU-hours each), in dev;
- "other" runs on one H100 for 2 hours, in dev, and is the only H100 job.
So A100 is $10 per GPU-hour: big $200, small $50, tiny $50. H100: other $1,000. By number of jobs,
each would get $325.
"""

from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest

from app.models.budget import BudgetEnvironment, BudgetPolicy
from app.models.cost import CostSnapshot
from app.models.experiment import Experiment, ExperimentAssignment
from app.models.job import Job
from app.models.team import Team
from app.services.budget_guardrails import BudgetGuardrailsService
from app.services.experiments import ExperimentService
from app.services.finance_forecast import FinanceForecastService
from app.services.gpu_cost_attribution import attribute_cost_by_model

DAY = date(2026, 1, 7)
COST_BY_MODEL = {"big": 200.0, "small": 50.0, "tiny": 50.0, "other": 1000.0}


def _job(team, name, hours, environment, gpu_type="a100", gpus=None):
    start = datetime(DAY.year, DAY.month, DAY.day, 8)
    return Job(
        job_id=name,
        team_id=team.id,
        model_name=name,
        provider="aws",
        gpu_type=gpu_type,
        gpu_count=gpus,
        job_type="training",
        environment=environment,
        project="search" if name == "small" else None,
        start_time=start,
        end_time=start + timedelta(hours=hours),
        status="completed",
    )


@pytest.fixture
def team(db_session):
    team = Team(name="One Split")
    db_session.add(team)
    db_session.flush()
    for gpu_type, cost in (("a100", "300"), ("h100", "1000")):
        db_session.add(
            CostSnapshot(team_id=team.id, date=DAY, provider="aws", gpu_type=gpu_type, cost_usd=Decimal(cost))
        )
    db_session.add_all(
        [
            _job(team, "big", 5, "prod", gpus=4),
            _job(team, "small", 5, "dev"),
            _job(team, "tiny", 5, "dev", gpus=1),
            _job(team, "other", 2, "dev", gpu_type="h100"),
        ]
    )
    db_session.commit()
    return team


def _budget(db_session, team, **scope):
    policy = BudgetPolicy(
        team_id=team.id, monthly_budget_usd=Decimal("5000"), alert_thresholds=[1.0], is_enabled=True, **scope
    )
    db_session.add(policy)
    db_session.commit()
    return BudgetGuardrailsService(db_session)._mtd_spend(policy, DAY, DAY)


def test_the_hand_calculation_is_what_cost_by_model_shows(db_session, team):
    shown = {m.model_name: round(m.cost_usd, 2) for m in attribute_cost_by_model(db_session, team.id, DAY, DAY).models}
    assert shown == COST_BY_MODEL


def test_a_scoped_budget_without_usage_data_counts_gpu_hours(db_session, team):
    assert _budget(db_session, team, environment=BudgetEnvironment.prod) == pytest.approx(200)
    assert _budget(db_session, team, environment=BudgetEnvironment.dev) == pytest.approx(1100)
    assert _budget(db_session, team, environment=BudgetEnvironment.dev, project="search") == pytest.approx(50)


def test_a_job_past_midnight_counts_on_both_days_of_a_scoped_budget(db_session, team):
    next_day = DAY + timedelta(days=1)
    db_session.add(CostSnapshot(team_id=team.id, date=next_day, provider="aws", gpu_type="v100", cost_usd=90))
    night = _job(team, "night", 20, "prod", gpu_type="v100")  # 08:00 to 04:00
    db_session.add(night)
    db_session.commit()
    policy = BudgetPolicy(
        team_id=team.id,
        environment=BudgetEnvironment.prod,
        monthly_budget_usd=Decimal("5000"),
        alert_thresholds=[1.0],
        is_enabled=True,
    )
    db_session.add(policy)
    db_session.commit()
    assert BudgetGuardrailsService(db_session)._mtd_spend(policy, next_day, next_day) == pytest.approx(90)


def test_the_finance_breakdown_equals_cost_by_model(db_session, team):
    breakdown, total = FinanceForecastService(db_session)._cost_breakdown(team.id, DAY, DAY)
    assert {row["model_name"]: row["total_cost"] for row in breakdown} == COST_BY_MODEL
    assert total == pytest.approx(1300)
    assert breakdown[0]["share_of_total"] == round(1000 / 1300, 4)


def test_a_model_name_with_a_bar_keeps_its_own_columns(db_session, team):
    job = db_session.query(Job).filter_by(job_id="other").one()
    job.model_name = "llama|v2"
    db_session.commit()
    breakdown, _ = FinanceForecastService(db_session)._cost_breakdown(team.id, DAY, DAY)
    assert (breakdown[0]["model_name"], breakdown[0]["environment"]) == ("llama|v2", "dev")


def test_an_experiment_is_charged_only_for_its_own_jobs(db_session, team):
    experiment = Experiment(
        team_id=team.id,
        name="Smaller runs",
        baseline_policy="a",
        optimized_policy="b",
        start_date=DAY,
        end_date=DAY,
        status="created",
    )
    db_session.add(experiment)
    db_session.flush()
    jobs = {job.job_id: job for job in db_session.query(Job).filter_by(team_id=team.id)}
    for name, group in (("big", "baseline"), ("small", "optimized")):
        db_session.add(ExperimentAssignment(experiment_id=experiment.id, job_id=jobs[name].id, group=group))
    db_session.commit()

    metrics = ExperimentService(db_session).compute_results(experiment=experiment).metrics

    assert metrics["baseline"]["total_cost"] == 200.0
    assert metrics["optimized"]["total_cost"] == 50.0
    assert metrics["summary"]["cost_delta_pct"] == -0.75
