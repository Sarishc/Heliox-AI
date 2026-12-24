"""HLX-091: two more recommendation types, each checked against hand-computed savings.

With no cost snapshots there is no measured rate, so every job is priced at the $3.50/GPU-hour
default. The window is Monday 2026-01-05 to Sunday 2026-01-11 (7 days).
"""

from datetime import date, datetime, timedelta

import pytest

from app.models.job import Job
from app.models.team import Team
from app.schemas.recommendation import RecommendationFilters, RecommendationSeverity, RecommendationType
from app.services.recommendations import RecommendationEngine

MONDAY = date(2026, 1, 5)
WINDOW_DAYS = 7
RATE = 3.50


@pytest.fixture
def team(db_session):
    t = Team(name="Types Team")
    db_session.add(t)
    db_session.commit()
    return t


def _job(db_session, team, job_id, start, hours=None, status="completed", gpus=None):
    db_session.add(
        Job(
            job_id=job_id,
            team_id=team.id,
            model_name="llm-ft",
            gpu_type="a100",
            provider="aws",
            start_time=start,
            end_time=start + timedelta(hours=hours) if hours is not None else None,
            status=status,
            gpu_count=gpus,
        )
    )
    db_session.commit()


def _recs(db_session, team, rec_type):
    filters = RecommendationFilters(
        start_date=MONDAY, end_date=MONDAY + timedelta(days=WINDOW_DAYS - 1), team_id=team.id
    )
    result = RecommendationEngine(db_session).generate_recommendations(filters)
    return [r for r in result.recommendations if r.type == rec_type]


# ── failed-job waste ─────────────────────────────────────────────────────────


def test_failed_jobs_waste_is_half_of_their_priced_runtime(db_session, team):
    start = datetime(2026, 1, 6, 10, 0)
    for i, hours in enumerate([4, 6, 2]):  # 12 GPU-hours
        _job(db_session, team, f"f{i}", start + timedelta(days=i), hours, status="failed")
    _job(db_session, team, "ok", start, 5, status="completed")  # not counted

    [rec] = _recs(db_session, team, RecommendationType.FAILED_JOB_WASTE)

    # 12 h x $3.50 = $42.00 spent on failed runs; half assumed avoidable = $21.00
    assert rec.estimated_savings_usd == 21.00
    assert rec.estimated_monthly_savings_usd == 90.00  # 21 / 7 x 30
    assert rec.window_days == WINDOW_DAYS
    assert rec.confidence == "low"
    assert rec.evidence.metadata["failed_job_count"] == 3
    assert rec.evidence.metadata["failed_gpu_hours"] == 12.0
    assert rec.evidence.hourly_rate_source == "default"
    assert "$42.00" in rec.savings_basis
    assert rec.action_steps


def test_two_failed_jobs_are_not_enough_for_a_pattern(db_session, team):
    start = datetime(2026, 1, 6, 10, 0)
    _job(db_session, team, "f0", start, 4, status="failed")
    _job(db_session, team, "f1", start + timedelta(days=1), 4, status="failed")

    assert _recs(db_session, team, RecommendationType.FAILED_JOB_WASTE) == []


def test_failed_jobs_without_an_end_time_are_ignored(db_session, team):
    start = datetime(2026, 1, 6, 10, 0)
    for i in range(3):
        _job(db_session, team, f"f{i}", start + timedelta(days=i), None, status="failed")

    assert _recs(db_session, team, RecommendationType.FAILED_JOB_WASTE) == []


def test_failed_jobs_outside_the_window_are_ignored(db_session, team):
    before = datetime(2026, 1, 1, 10, 0)
    for i in range(3):
        _job(db_session, team, f"f{i}", before + timedelta(days=i), 4, status="failed")  # Jan 1-3

    assert _recs(db_session, team, RecommendationType.FAILED_JOB_WASTE) == []


# ── forgotten running jobs ───────────────────────────────────────────────────


def test_job_running_for_a_week_is_high_severity_and_priced_past_48_hours(db_session, team):
    _job(db_session, team, "stuck", datetime(2026, 1, 5, 0, 0), status="running")

    [rec] = _recs(db_session, team, RecommendationType.STALE_RUNNING_JOB)

    # Still "running" at the end of the window: 168 h. Hours past the 48 h threshold: 120 x $3.50
    assert rec.evidence.job_id == "stuck"
    assert rec.evidence.job_runtime_hours == 168.0
    assert rec.estimated_savings_usd == 420.00
    assert rec.estimated_monthly_savings_usd == 0.0  # one job, nothing says it repeats
    assert rec.severity == RecommendationSeverity.HIGH
    assert rec.confidence == "low"
    assert "120.0 h" in rec.savings_basis


def test_stale_job_severity_steps_down_with_runtime(db_session, team):
    _job(db_session, team, "three-days", datetime(2026, 1, 9, 0, 0), status="running")  # 72 h
    _job(db_session, team, "four-days", datetime(2026, 1, 8, 0, 0), status="running")  # 96 h

    recs = {r.evidence.job_id: r for r in _recs(db_session, team, RecommendationType.STALE_RUNNING_JOB)}

    assert recs["three-days"].severity == RecommendationSeverity.LOW
    assert recs["three-days"].estimated_savings_usd == 84.00  # 24 x 3.50
    assert recs["four-days"].severity == RecommendationSeverity.MEDIUM
    assert recs["four-days"].estimated_savings_usd == 168.00  # 48 x 3.50


def test_recently_started_or_finished_jobs_are_not_stale(db_session, team):
    _job(db_session, team, "recent", datetime(2026, 1, 10, 12, 0), status="running")  # 36 h
    _job(db_session, team, "done", datetime(2026, 1, 5, 0, 0), 100, status="completed")
    _job(db_session, team, "ended-but-running", datetime(2026, 1, 5, 0, 0), 100, status="running")

    assert _recs(db_session, team, RecommendationType.STALE_RUNNING_JOB) == []


def test_stale_runtime_never_counts_hours_in_the_future(db_session, team):
    # The window ends far in the future; the job cannot have run for longer than since it started
    start = datetime.utcnow() - timedelta(hours=60)
    db_session.add(
        Job(
            job_id="live",
            team_id=team.id,
            model_name="m",
            gpu_type="a100",
            provider="aws",
            start_time=start,
            status="running",
        )
    )
    db_session.commit()
    filters = RecommendationFilters(
        start_date=start.date(), end_date=start.date() + timedelta(days=365), team_id=team.id
    )

    recs = [
        r
        for r in RecommendationEngine(db_session).generate_recommendations(filters).recommendations
        if r.type == RecommendationType.STALE_RUNNING_JOB
    ]

    assert len(recs) == 1
    assert 59.9 <= recs[0].evidence.job_runtime_hours <= 61.0


def test_new_types_have_roi_labels():
    from app.services.roi_dashboard import TYPE_LABELS

    assert RecommendationType.FAILED_JOB_WASTE.value in TYPE_LABELS
    assert RecommendationType.STALE_RUNNING_JOB.value in TYPE_LABELS


def test_failed_job_waste_is_medium_severity_from_500_dollars_of_failed_spend(db_session, team):
    start = datetime(2026, 1, 6, 10, 0)
    for i in range(3):  # 3 x 50 h x $3.50 = $525
        _job(db_session, team, f"big{i}", start + timedelta(days=i), 50, status="failed")

    [rec] = _recs(db_session, team, RecommendationType.FAILED_JOB_WASTE)

    assert rec.severity == RecommendationSeverity.MEDIUM
    assert rec.estimated_savings_usd == 262.50


def test_same_named_teams_are_not_merged(db_session, team):
    other = Team(name=team.name)
    db_session.add(other)
    db_session.commit()
    start = datetime(2026, 1, 6, 10, 0)
    for i in range(2):
        _job(db_session, team, f"a{i}", start + timedelta(days=i), 4, status="failed")
        _job(db_session, other, f"b{i}", start + timedelta(days=i), 4, status="failed")

    filters = RecommendationFilters(start_date=MONDAY, end_date=MONDAY + timedelta(days=6))
    result = RecommendationEngine(db_session).generate_recommendations(filters, allow_global=True)

    assert [r for r in result.recommendations if r.type == RecommendationType.FAILED_JOB_WASTE] == []


def test_failed_job_waste_counts_every_gpu_of_a_job(db_session, team):
    start = datetime(2026, 1, 6, 10, 0)
    for i, gpus in enumerate([8, 2, None]):  # 4 h x (8 + 2 + 1 GPUs) = 44 GPU-hours
        _job(db_session, team, f"multi{i}", start + timedelta(days=i), 4, status="failed", gpus=gpus)

    [rec] = _recs(db_session, team, RecommendationType.FAILED_JOB_WASTE)

    assert rec.evidence.metadata["failed_gpu_hours"] == 44.0
    assert rec.estimated_savings_usd == 77.00  # 44 x $3.50 x 50%


def test_a_forgotten_job_is_priced_for_every_gpu(db_session, team):
    _job(db_session, team, "eight", datetime(2026, 1, 9, 0, 0), status="running", gpus=8)  # 72 h, 24 past the limit

    [rec] = _recs(db_session, team, RecommendationType.STALE_RUNNING_JOB)

    assert rec.estimated_savings_usd == 672.00  # 24 h x 8 GPUs x $3.50
    assert "8 GPUs" in rec.savings_basis
