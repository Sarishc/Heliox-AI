"""Forecasting service for GPU usage and cost predictions."""

import hashlib
import json
import logging
from datetime import date, datetime, timedelta, timezone
from typing import Callable, Dict, List, Optional, Sequence, Tuple
from uuid import UUID

import numpy as np
from sqlalchemy import select, func
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.gpu_names import canonical_gpu
from app.models.cost import CostSnapshot, UsageSnapshot

logger = logging.getLogger(__name__)
settings = get_settings()

# Forecasting configuration
MIN_DATA_POINTS_FOR_FORECAST = 7  # Minimum days for any forecast
DEFAULT_HORIZON_DAYS = 7
MAX_HORIZON_DAYS = 30
CACHE_TTL_SECONDS = 3600  # 1 hour


class ForecastingService:
    """
    Service for generating usage and cost forecasts.

    A moving average with the weekday pattern and the trend, with confidence bands from recent errors.
    """

    def __init__(self, db_session: Session, redis_client=None):
        self.db = db_session
        self.redis = redis_client

    def _generate_cache_key(
        self,
        forecast_type: str,
        team_id: Optional[UUID],
        provider: Optional[str],
        gpu_type: Optional[str],
        horizon_days: int,
        history: Sequence[Tuple[date, float]] = (),
    ) -> str:
        """Generate cache key for forecast results."""
        key_data = {
            "type": forecast_type,
            "team_id": str(team_id) if team_id else "none",
            "provider": provider or "all",
            "gpu_type": gpu_type or "all",
            "horizon": horizon_days,
            "history": [(str(day), value) for day, value in history],
        }
        key_str = json.dumps(key_data, sort_keys=True)
        return f"forecast:{hashlib.md5(key_str.encode()).hexdigest()}"

    def _get_cached_forecast(self, cache_key: str) -> Optional[Dict]:
        """Retrieve cached forecast if available."""
        if not self.redis:
            return None

        try:
            cached = self.redis.get(cache_key)
            if cached:
                logger.info(f"Cache hit for forecast: {cache_key}")
                return json.loads(cached)
        except Exception as e:
            logger.warning(f"Redis cache read error: {e}")

        return None

    def _cache_forecast(self, cache_key: str, forecast_data: Dict) -> None:
        """Cache forecast results."""
        if not self.redis:
            return

        try:
            self.redis.setex(cache_key, CACHE_TTL_SECONDS, json.dumps(forecast_data, default=str))
            logger.info(f"Cached forecast: {cache_key}")
        except Exception as e:
            logger.warning(f"Redis cache write error: {e}")

    def _stored_names(self, model, team_id: Optional[UUID], gpu_type: str) -> List[str]:
        """Every spelling under which this GPU type is stored."""
        names = select(model.gpu_type).distinct()
        if team_id:
            names = names.where(model.team_id == team_id)
        return [name for name in self.db.scalars(names) if canonical_gpu(name) == canonical_gpu(gpu_type)]

    def _fetch_usage_history(
        self, team_id: Optional[UUID], provider: Optional[str], gpu_type: Optional[str]
    ) -> List[Tuple[date, float]]:
        """Fetch historical usage data."""
        query = (
            select(
                UsageSnapshot.date,
                func.sum(UsageSnapshot.gpu_hours).label("total_hours"),
            )
            .group_by(UsageSnapshot.date)
            .order_by(UsageSnapshot.date)
        )

        if team_id:
            query = query.where(UsageSnapshot.team_id == team_id)
        if provider:
            query = query.where(UsageSnapshot.provider == provider.lower())
        if gpu_type:
            query = query.where(UsageSnapshot.gpu_type.in_(self._stored_names(UsageSnapshot, team_id, gpu_type)))

        result = self.db.execute(query).all()
        return [(row.date, float(row.total_hours)) for row in result]

    def _fetch_cost_history(
        self, team_id: Optional[UUID], provider: Optional[str], gpu_type: Optional[str]
    ) -> List[Tuple[date, float]]:
        """Fetch historical cost data."""
        query = (
            select(CostSnapshot.date, func.sum(CostSnapshot.cost_usd).label("total_cost"))
            .group_by(CostSnapshot.date)
            .order_by(CostSnapshot.date)
        )

        if team_id:
            query = query.where(CostSnapshot.team_id == team_id)
        if provider:
            query = query.where(CostSnapshot.provider == provider.lower())
        if gpu_type:
            query = query.where(CostSnapshot.gpu_type.in_(self._stored_names(CostSnapshot, team_id, gpu_type)))

        result = self.db.execute(query).all()
        return [(row.date, float(row.total_cost)) for row in result]

    def _fill_missing_dates(
        self, data: List[Tuple[date, float]], start_date: date, end_date: date
    ) -> List[Tuple[date, float]]:
        """Fill missing dates with interpolated values."""
        if not data:
            return []

        # Create a dict for quick lookup
        data_dict = dict(data)

        # Fill all dates in range
        filled = []
        current_date = start_date
        while current_date <= end_date:
            if current_date in data_dict:
                filled.append((current_date, data_dict[current_date]))
            else:
                # Simple forward fill (use last known value)
                if filled:
                    filled.append((current_date, filled[-1][1]))
                else:
                    filled.append((current_date, 0.0))
            current_date += timedelta(days=1)

        return filled

    def _moving_average_forecast(
        self, historical_values: np.ndarray, horizon: int, window: int = 7
    ) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
        """
        The average of the last week, plus the trend, shaped by the usual weekday pattern.

        The trend counts only as far as it explains the last four weeks (its R squared), so steady
        growth is continued in full, while one spike or a quiet weekend isn't taken for a trend. The
        weekday pattern needs three weeks of history. A single odd day doesn't move the forecast, but it
        does widen the band.

        Returns:
            forecast: Point forecast
            lower_bound: Lower confidence bound
            upper_bound: Upper confidence bound
        """
        values = np.asarray(historical_values, dtype=float)
        recent = values[-28:]
        n = len(recent)
        weekday = self._weekday_pattern(values)
        pattern = weekday[(np.arange(n) - n) % 7]
        level = recent / np.where(pattern > 0, pattern, 1)  # the days without their weekday effect
        usual = self._without_one_off(level)
        if not np.array_equal(usual, level):
            # The odd day bent the weekday pattern too: work it out again without that day
            values = np.concatenate([values[:-n], usual * np.where(pattern > 0, pattern, 1)])
            weekday = self._weekday_pattern(values)
            pattern = weekday[(np.arange(n) - n) % 7]
            level = recent / np.where(pattern > 0, pattern, 1)
            usual = self._without_one_off(level)
        slope = self._trusted_slope(usual)
        width = min(window, n)
        steps = np.arange(1, horizon + 1)
        # The week's average sits in the middle of the week, so the trend starts from there
        forecast = (usual[-width:].mean() + slope * ((width - 1) / 2 + steps)) * weekday[(steps - 1) % 7]
        forecast = np.maximum(forecast, 0)

        # 95% band, from how far off the days before, continued the same way, were on each recent day
        errors = []
        for i in range(min(3, n - 1), n):
            before = level[max(0, i - 7) : i]
            errors.append(level[i] - before.mean() - slope * (len(before) + 1) / 2)
        spread = float(np.sqrt(np.mean(np.square(errors)))) if errors else 0.0
        band = 1.96 * spread * np.sqrt(1 + steps / 7)
        return forecast, np.maximum(forecast - band, 0), forecast + band

    @staticmethod
    def _without_one_off(level: np.ndarray) -> np.ndarray:
        """Replaces the one day of the last weeks that is far off both its neighbours. Several such days are normal."""
        if len(level) < 14:
            return level
        middle = np.median([level[:-2], level[1:-1], level[2:]], axis=0)
        odd = np.flatnonzero(np.abs(level[1:-1] - middle) > 0.5 * middle)
        if len(odd) != 1:
            return level
        usual = level.copy()
        usual[odd[0] + 1] = middle[odd[0]]
        return usual

    @staticmethod
    def _trusted_slope(values: np.ndarray) -> float:
        """The change per day, times the share of the ups and downs that it explains."""
        if len(values) < 3:
            return 0.0
        x = np.arange(len(values))
        slope, start = np.polyfit(x, values, 1)
        total = float(((values - values.mean()) ** 2).sum())
        if total <= 1e-9 * max(abs(values.mean()), 1.0) ** 2:
            return 0.0
        explained = 1 - float(((values - slope * x - start) ** 2).sum()) / total
        return float(slope) * max(explained, 0.0)

    @staticmethod
    def _weekday_pattern(values: np.ndarray) -> np.ndarray:
        """How each of the next seven days usually compares with the trend line (1.0 = on it)."""
        weeks = min(len(values) // 7, 4)
        if weeks < 3:
            return np.ones(7)
        recent = values[-7 * weeks :]
        x = np.arange(len(recent))
        slope, start = np.polyfit(x, recent, 1)
        line = slope * x + start
        if line.min() <= 0:
            return np.ones(7)
        pattern = np.median((recent / line).reshape(weeks, 7), axis=0)
        return pattern / pattern.mean() if pattern.mean() > 0 else np.ones(7)

    def forecast_usage(self, team_id: Optional[UUID] = None, **options) -> Dict:
        """GPU-hours forecast; see `_forecast` for the options."""
        return self._forecast("usage", self._fetch_usage_history, team_id, **options)

    def forecast_spend(self, team_id: Optional[UUID] = None, **options) -> Dict:
        """Spend forecast; see `_forecast` for the options."""
        return self._forecast("spend", self._fetch_cost_history, team_id, **options)

    def _forecast(
        self,
        kind: str,
        fetch_history: Callable[..., List[Tuple[date, float]]],
        team_id: Optional[UUID],
        provider: Optional[str] = None,
        gpu_type: Optional[str] = None,
        horizon_days: int = DEFAULT_HORIZON_DAYS,
        allow_global: bool = False,
        as_of: Optional[date] = None,
    ) -> Dict:
        """
        Args:
            provider: Filter by provider (e.g., 'aws', 'gcp')
            gpu_type: Filter by GPU type (e.g., 'a100', 'h100')
            horizon_days: Number of days to forecast (1-30)
            as_of: The day to forecast from, today by default. It isn't over, so it is not history

        Returns:
            Dictionary with historical and forecast data
        """
        # Guard: enforce team scope in multi-tenant mode
        if settings.MULTI_TENANT and not allow_global and not team_id:
            return {
                "error": "team_id is required for forecasts in multi-tenant mode.",
                "historical": [],
                "forecast": [],
            }

        horizon_days = max(1, min(horizon_days, MAX_HORIZON_DAYS))
        as_of = as_of or datetime.now(timezone.utc).date()
        history = fetch_history(team_id, provider, gpu_type)
        finished = [row for row in history if row[0] < as_of]
        if len(finished) >= MIN_DATA_POINTS_FOR_FORECAST:
            history = finished

        if len(history) < MIN_DATA_POINTS_FOR_FORECAST:
            logger.warning(f"Insufficient data for forecast: {len(history)} days")
            return {
                "error": f"Insufficient historical data. Need at least {MIN_DATA_POINTS_FOR_FORECAST} days, found {len(history)}.",
                "days_found": len(history),
                "days_needed": MIN_DATA_POINTS_FOR_FORECAST,
                "historical": [],
                "forecast": [],
            }

        # The history is part of the key: new or corrected data is never answered from an old forecast
        cache_key = self._generate_cache_key(kind, team_id, provider, gpu_type, horizon_days, history)
        cached = self._get_cached_forecast(cache_key)
        if cached:
            return cached

        logger.info(f"Generating {kind} forecast: provider={provider}, gpu_type={gpu_type}, horizon={horizon_days}")
        end_date = history[-1][0]
        history_filled = self._fill_missing_dates(history, history[0][0], end_date)
        values = np.array([v for _, v in history_filled])
        forecast_values, lower, upper = self._moving_average_forecast(values, horizon_days)

        result = {
            "provider": provider,
            "gpu_type": gpu_type,
            "horizon_days": horizon_days,
            "forecast_method": "moving_average",
            "historical": [{"date": str(d), "value": float(v)} for d, v in history_filled],
            "forecast": [
                {
                    "date": str(end_date + timedelta(days=i + 1)),
                    "value": float(forecast_values[i]),
                    "lower_bound": float(lower[i]),
                    "upper_bound": float(upper[i]),
                }
                for i in range(horizon_days)
            ],
            "metadata": {
                "historical_data_points": len(values),
                "forecast_generated_at": str(date.today()),
            },
        }
        self._cache_forecast(cache_key, result)
        return result
