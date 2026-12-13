"""HLX-088: every recommendation shows the numbers behind it, a confidence, $/month and what to do.

All dollar figures below are worked out by hand from the seeded data, so a change to the maths
shows up here as a wrong number rather than a silently different estimate.
"""

from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest

from app.models.cost import CostSnapshot, UsageSnapshot
from app.models.job import Job
from app.models.team import Team
from app.schemas.recommendation import RecommendationFilters, RecommendationType
from app.services.recommendations import RecommendationEngine

MONDAY = date(2026, 1, 5)
WEEK = 7


@pytest.fixture
def team(db_session):
    t = Team(name="Evidence Team")
    db_session.add(t)
    db_session.commit()
    return t


def _seed_spend(db_session, team, days, daily_cost="1000.00", utilization=0.25, allocated=24.0):
    for i in range(days):
        day = MONDAY + timedelta(days=i)
        db_session.add(
            CostSnapshot(team_id=team.id, date=day, provider="aws", gpu_type="a100", cost_usd=Decimal(daily_cost))
        )
        db_session.add(
            UsageSnapshot(
                team_id=team.id,
                date=day,
                provider="aws",
                gpu_type="a100",
                gpu_hours=Decimal(str(allocated * utilization)),
                allocated_gpu_hours=Decimal(str(allocated)),
            )
        )
    db_session.commit()


def _job(db_session, team, job_id, start, hours, status="completed"):
    db_session.add(
        Job(
            job_id=job_id,
            team_id=team.id,
            model_name="llm-ft",
            gpu_type="a100",
            provider="aws",
            start_time=start,
            end_time=start + timedelta(hours=hours),
            status=status,
        )
    )
    db_session.commit()


def _recs(db_session, team, rec_type, days=WEEK):
    filters = RecommendationFilters(start_date=MONDAY, end_date=MONDAY + timedelta(days=days - 1), team_id=team.id)
    result = RecommendationEngine(db_session).generate_recommendations(filters)
    return result, [r for r in result.recommendations if r.type == rec_type]


# ── idle GPUs ────────────────────────────────────────────────────────────────


def test_idle_gpu_evidence_and_monthly_savings(db_session, team):
    # 7 days x $1,000 = $7,000 measured spend, 25% busy -> 75% idle -> $5,250 over 7 days
    _seed_spend(db_session, team, days=7)

    _, [rec] = _recs(db_session, team, RecommendationType.IDLE_GPU)

    assert rec.estimated_savings_usd == 5250.00
    assert rec.window_days == 7
    assert rec.estimated_monthly_savings_usd == 22500.00  # 5,250 / 7 x 30
    assert rec.confidence == "high"  # a full week, every dollar measured by the agent
    assert "$7,000.00" in rec.savings_basis and "75.0%" in rec.savings_basis and "$5,250.00" in rec.savings_basis
    assert rec.action_steps and all(step.strip() for step in rec.action_steps)
    assert rec.evidence.actual_usage_hours == 42.0  # 7 x 24 x 0.25
    assert rec.evidence.expected_usage_hours == 168.0


@pytest.mark.parametrize("days, confidence", [(3, "medium"), (2, "low")])
def test_idle_gpu_confidence_drops_with_fewer_measured_days(db_session, team, days, confidence):
    _seed_spend(db_session, team, days=days)

    _, [rec] = _recs(db_session, team, RecommendationType.IDLE_GPU, days=days)

    assert rec.confidence == confidence
    assert rec.confidence_reason


def test_idle_monthly_savings_use_measured_days_only(db_session, team):
    # 7 days of spend but only 4 with agent data: idle $ comes from those 4 days, so $/month does too
    _seed_spend(db_session, team, days=4)
    for i in range(4, 7):
        db_session.add(
            CostSnapshot(
                team_id=team.id,
                date=MONDAY + timedelta(days=i),
                provider="aws",
                gpu_type="a100",
                cost_usd=Decimal("1000.00"),
            )
        )
    db_session.commit()

    _, [rec] = _recs(db_session, team, RecommendationType.IDLE_GPU)

    assert rec.estimated_savings_usd == 3000.00  # 4 x $1,000 x 75%
    assert rec.estimated_monthly_savings_usd == 22500.00  # 3,000 / 4 x 30
    assert rec.confidence == "medium"  # only 4/7 of spend measured


# ── long-running jobs ────────────────────────────────────────────────────────


def test_long_running_job_priced_at_the_teams_measured_rate(db_session, team):
    # $7,000 over 168 allocated GPU-hours = $41.666…/h; 30h job, 20% shorter = 6h -> $250.00
    _seed_spend(db_session, team, days=7, utilization=0.9)
    _job(db_session, team, "job-long", datetime(2026, 1, 6, 20, 0), hours=30)

    _, [rec] = _recs(db_session, team, RecommendationType.LONG_RUNNING_JOB)

    assert rec.estimated_savings_usd == 250.00
    assert rec.evidence.hourly_rate_usd == pytest.approx(41.67, abs=0.01)
    assert rec.evidence.hourly_rate_source == "measured"
    assert rec.estimated_monthly_savings_usd == 1071.43  # 250 / 7 x 30
    assert rec.confidence == "medium"
    assert "6.0" in rec.savings_basis and "$250.00" in rec.savings_basis


def test_long_running_job_without_cost_data_uses_the_default_rate_at_low_confidence(db_session, team):
    # No spend data: $3.50/h default; 30h x 20% x $3.50 = $21.00
    _job(db_session, team, "job-long", datetime(2026, 1, 6, 20, 0), hours=30)

    _, [rec] = _recs(db_session, team, RecommendationType.LONG_RUNNING_JOB)

    assert rec.estimated_savings_usd == 21.00
    assert rec.evidence.hourly_rate_usd == 3.50
    assert rec.evidence.hourly_rate_source == "default"
    assert rec.confidence == "low"
    assert "default" in rec.confidence_reason.lower()


# ── business-hours jobs ──────────────────────────────────────────────────────


def test_business_hours_jobs_evidence(db_session, team):
    # Three 2h jobs starting 10:00 Mon-Wed: 6h x $3.50 x 10% = $2.10
    for i in range(3):
        _job(db_session, team, f"job-day-{i}", datetime(2026, 1, 5 + i, 10, 0), hours=2)

    _, [rec] = _recs(db_session, team, RecommendationType.OFF_HOURS_USAGE)

    assert rec.estimated_savings_usd == 2.10
    assert rec.estimated_monthly_savings_usd == 9.00  # 2.10 / 7 x 30
    assert rec.confidence == "low"  # assumes off-peak or reserved capacity exists
    assert rec.action_steps


# ── totals ───────────────────────────────────────────────────────────────────


def test_response_totals_monthly_savings(db_session, team):
    _seed_spend(db_session, team, days=7, utilization=0.25)
    _job(db_session, team, "job-long", datetime(2026, 1, 6, 20, 0), hours=30)

    result, _ = _recs(db_session, team, RecommendationType.IDLE_GPU)

    assert result.total_estimated_monthly_savings_usd == pytest.approx(
        sum(r.estimated_monthly_savings_usd for r in result.recommendations), abs=0.01
    )
    assert result.total_estimated_monthly_savings_usd > 0
