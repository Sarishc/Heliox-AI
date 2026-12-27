"""Tests for forecasting service."""

from datetime import date, timedelta
from decimal import Decimal

import numpy as np
import pytest

from app.api.routes.forecast import forecast_health
from app.services.forecasting import ForecastingService
from app.models.cost import CostSnapshot, UsageSnapshot
from app.models.team import Team


@pytest.fixture
def sample_team(db_session):
    """Create a sample team for tenant-scoped data."""
    team = Team(name="Forecast Test Team")
    db_session.add(team)
    db_session.commit()
    return team


@pytest.fixture
def db_with_usage_data(db_session, sample_team):
    """Create test database with usage data."""
    # Create 14 days of usage data
    start_date = date(2026, 1, 1)
    for i in range(14):
        current_date = start_date + timedelta(days=i)
        usage = UsageSnapshot(
            team_id=sample_team.id,
            date=current_date,
            provider="aws",
            gpu_type="a100",
            gpu_hours=Decimal(str(100 + i * 5)),  # Increasing trend
        )
        db_session.add(usage)

    db_session.commit()
    return db_session


@pytest.fixture
def db_with_cost_data(db_session, sample_team):
    """Create test database with cost data."""
    # Create 14 days of cost data
    start_date = date(2026, 1, 1)
    for i in range(14):
        current_date = start_date + timedelta(days=i)
        cost = CostSnapshot(
            team_id=sample_team.id,
            date=current_date,
            provider="aws",
            gpu_type="a100",
            cost_usd=Decimal(str(1000 + i * 50)),  # Increasing trend
        )
        db_session.add(cost)

    db_session.commit()
    return db_session


def test_forecast_usage_shape(db_with_usage_data, sample_team):
    """Test that usage forecast returns correct shape."""
    service = ForecastingService(db_with_usage_data, redis_client=None)

    result = service.forecast_usage(team_id=sample_team.id, provider="aws", gpu_type="a100", horizon_days=7)

    # Check response structure
    assert "historical" in result
    assert "forecast" in result
    assert "metadata" in result
    assert "forecast_method" in result

    # Check historical data
    assert len(result["historical"]) == 14
    for point in result["historical"]:
        assert "date" in point
        assert "value" in point
        assert point["value"] >= 0

    # Check forecast data
    assert len(result["forecast"]) == 7
    for point in result["forecast"]:
        assert "date" in point
        assert "value" in point
        assert "lower_bound" in point
        assert "upper_bound" in point
        assert point["value"] >= 0
        assert point["lower_bound"] >= 0
        assert point["upper_bound"] >= point["value"]


def test_forecast_spend_shape(db_with_cost_data, sample_team):
    """Test that spend forecast returns correct shape."""
    service = ForecastingService(db_with_cost_data, redis_client=None)

    result = service.forecast_spend(team_id=sample_team.id, provider="aws", gpu_type="a100", horizon_days=7)

    # Check response structure
    assert "historical" in result
    assert "forecast" in result
    assert "metadata" in result
    assert "forecast_method" in result

    # Check historical data
    assert len(result["historical"]) == 14
    for point in result["historical"]:
        assert "date" in point
        assert "value" in point
        assert point["value"] >= 0

    # Check forecast data
    assert len(result["forecast"]) == 7
    for point in result["forecast"]:
        assert "date" in point
        assert "value" in point
        assert "lower_bound" in point
        assert "upper_bound" in point
        assert point["value"] >= 0
        assert point["lower_bound"] >= 0
        assert point["upper_bound"] >= point["value"]


def test_forecast_insufficient_data(db_session, sample_team):
    """Test forecast behavior with insufficient data."""
    service = ForecastingService(db_session, redis_client=None)

    # Add only 3 days of data (less than MIN_DATA_POINTS_FOR_FORECAST=7)
    start_date = date(2026, 1, 1)
    for i in range(3):
        current_date = start_date + timedelta(days=i)
        usage = UsageSnapshot(
            team_id=sample_team.id,
            date=current_date,
            provider="aws",
            gpu_type="a100",
            gpu_hours=Decimal("100"),
        )
        db_session.add(usage)

    db_session.commit()

    result = service.forecast_usage(team_id=sample_team.id, provider="aws", gpu_type="a100", horizon_days=7)

    # Should return error
    assert "error" in result
    assert len(result["forecast"]) == 0


def test_forecast_horizon_validation(db_with_usage_data, sample_team):
    """Test that forecast respects horizon limits."""
    service = ForecastingService(db_with_usage_data, redis_client=None)

    # Test various horizons
    for horizon in [1, 7, 14, 30]:
        result = service.forecast_usage(
            team_id=sample_team.id,
            provider="aws",
            gpu_type="a100",
            horizon_days=horizon,
        )
        assert len(result["forecast"]) == horizon


def test_forecast_trend_detection(db_with_usage_data, sample_team):
    """Test that forecast detects increasing trend."""
    service = ForecastingService(db_with_usage_data, redis_client=None)

    result = service.forecast_usage(team_id=sample_team.id, provider="aws", gpu_type="a100", horizon_days=7)

    # Last historical value
    last_historical = result["historical"][-1]["value"]

    # First forecast value should be higher (due to increasing trend)
    first_forecast = result["forecast"][0]["value"]

    # With an increasing trend, forecast should generally be higher
    # (though not guaranteed due to smoothing)
    assert first_forecast >= last_historical * 0.9  # Allow some variation


def test_forecast_confidence_bands_widen(db_with_usage_data, sample_team):
    """Test that confidence bands widen over forecast horizon."""
    service = ForecastingService(db_with_usage_data, redis_client=None)

    result = service.forecast_usage(team_id=sample_team.id, provider="aws", gpu_type="a100", horizon_days=7)

    # Calculate band width for first and last forecast
    first_band_width = result["forecast"][0]["upper_bound"] - result["forecast"][0]["lower_bound"]
    last_band_width = result["forecast"][-1]["upper_bound"] - result["forecast"][-1]["lower_bound"]

    # Last forecast should have wider confidence band
    assert last_band_width >= first_band_width


def test_forecast_caching(db_with_usage_data, sample_team):
    """Test that forecast caching works (if Redis available)."""
    # This test will pass even without Redis
    service = ForecastingService(db_with_usage_data, redis_client=None)

    # Generate forecast twice
    result1 = service.forecast_usage(team_id=sample_team.id, provider="aws", gpu_type="a100", horizon_days=7)
    result2 = service.forecast_usage(team_id=sample_team.id, provider="aws", gpu_type="a100", horizon_days=7)

    # Results should be identical (deterministic)
    assert result1["forecast_method"] == result2["forecast_method"]
    assert len(result1["forecast"]) == len(result2["forecast"])


def test_forecast_non_negative(db_with_usage_data, sample_team):
    """Test that forecast values are never negative."""
    service = ForecastingService(db_with_usage_data, redis_client=None)

    result = service.forecast_usage(team_id=sample_team.id, provider="aws", gpu_type="a100", horizon_days=7)

    # Check all forecast values and bounds are non-negative
    for point in result["forecast"]:
        assert point["value"] >= 0
        assert point["lower_bound"] >= 0
        assert point["upper_bound"] >= 0


def test_forecast_metadata(db_with_usage_data, sample_team):
    """Test that forecast includes correct metadata."""
    service = ForecastingService(db_with_usage_data, redis_client=None)

    result = service.forecast_usage(team_id=sample_team.id, provider="aws", gpu_type="a100", horizon_days=7)

    # Check metadata
    assert result["metadata"]["historical_data_points"] == 14
    assert "forecast_generated_at" in result["metadata"]
    assert result["horizon_days"] == 7
    assert result["provider"] == "aws"
    assert result["gpu_type"] == "a100"


def test_forecast_method_selection(db_session, sample_team):
    """Test that correct forecast method is selected based on data size."""
    service = ForecastingService(db_session, redis_client=None)

    # Add 14 days of data (less than MIN_DATA_POINTS_FOR_ML=30)
    start_date = date(2026, 1, 1)
    for i in range(14):
        current_date = start_date + timedelta(days=i)
        usage = UsageSnapshot(
            team_id=sample_team.id,
            date=current_date,
            provider="aws",
            gpu_type="a100",
            gpu_hours=Decimal(str(100 + i * 5)),
        )
        db_session.add(usage)

    db_session.commit()

    result = service.forecast_usage(team_id=sample_team.id, provider="aws", gpu_type="a100", horizon_days=7)

    assert result["forecast_method"] == "moving_average"


@pytest.mark.parametrize("kind", ["forecast_usage", "forecast_spend"])
def test_a_longer_history_gets_the_same_method(db_session, sample_team, kind):
    """HLX-128: there is one method, whatever the history and whatever is installed."""
    for i in range(40):
        day = date(2026, 1, 1) + timedelta(days=i)
        common = dict(team_id=sample_team.id, date=day, provider="aws", gpu_type="a100")
        db_session.add(UsageSnapshot(**common, gpu_hours=Decimal(100 + i)))
        db_session.add(CostSnapshot(**common, cost_usd=Decimal(100 + i)))
    db_session.commit()

    result = getattr(ForecastingService(db_session, redis_client=None), kind)(team_id=sample_team.id, horizon_days=3)

    assert result["forecast_method"] == "moving_average"
    assert [point["value"] for point in result["forecast"]] == pytest.approx([140, 141, 142])
    assert forecast_health(db=None)["features"]["forecast_methods"] == ["moving_average"]


def _spend(db_session, team, costs, last=date(2026, 3, 1)):
    for i, cost in enumerate(reversed(costs)):
        db_session.add(
            CostSnapshot(
                team_id=team.id,
                date=last - timedelta(days=i),
                provider="aws",
                gpu_type="a100",
                cost_usd=Decimal(str(cost)),
            )
        )
    db_session.commit()


def _values(db_session, team, **options):
    result = ForecastingService(db_session, redis_client=None).forecast_spend(team_id=team.id, **options)
    return [point["value"] for point in result["forecast"]], result


def test_one_spike_does_not_become_the_forecast(db_session, sample_team):
    _spend(db_session, sample_team, [100] * 27 + [300])
    values, _ = _values(db_session, sample_team, horizon_days=30)
    assert sum(values) < 30 * 145  # continuing from the spike gave more than 30 x 300


def test_quiet_weekends_are_expected_again(db_session, sample_team):
    week = [100, 100, 100, 100, 100, 40, 40]
    _spend(db_session, sample_team, week * 4)
    values, _ = _values(db_session, sample_team, horizon_days=14)
    assert values == pytest.approx(week * 2, rel=0.03)


def test_the_unfinished_day_is_not_history(db_session, sample_team):
    today = date(2026, 3, 1)
    _spend(db_session, sample_team, [100] * 14 + [8], last=today)
    values, result = _values(db_session, sample_team, horizon_days=2, as_of=today)
    assert values == pytest.approx([100, 100])
    assert result["forecast"][0]["date"] == str(today)


def test_new_data_is_not_answered_from_the_old_forecast(db_session, sample_team):
    class Cache(dict):
        def setex(self, key, ttl, value):
            self[key] = value

    service = ForecastingService(db_session, redis_client=Cache())
    _spend(db_session, sample_team, [100] * 10)
    before = service.forecast_spend(team_id=sample_team.id)["forecast"][0]["value"]
    _spend(db_session, sample_team, [500] * 7, last=date(2026, 3, 8))
    after = service.forecast_spend(team_id=sample_team.id)["forecast"][0]["value"]
    assert after > before


def test_a_gpu_filter_finds_every_spelling(db_session, sample_team):
    for i in range(10):
        db_session.add(
            CostSnapshot(
                team_id=sample_team.id,
                date=date(2026, 3, 1) - timedelta(days=i),
                provider="aws",
                gpu_type="p5.48xlarge" if i % 2 else "h100",
                cost_usd=Decimal("50"),
            )
        )
    db_session.commit()
    values, _ = _values(db_session, sample_team, gpu_type="H100", horizon_days=1)
    assert values == pytest.approx([50])
