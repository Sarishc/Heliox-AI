"""Writes each request's cost onto its InferenceSpan, and the daily summaries per model.

The costs themselves come from `serving_costs`. A day is always costed as a whole: each request's share
depends on all requests of that day, so costing a batch by itself would charge the day's bill to every batch.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional
from uuid import UUID

from sqlalchemy import case, delete, func, select, update
from sqlalchemy.orm import Session

from app.models.inference import InferenceSpan, ModelCostSummary
from app.services.serving_costs import as_day, gpu_rates, in_days, span_cost, span_key

logger = logging.getLogger(__name__)


@dataclass
class AttributionResult:
    spans_attributed: int = 0
    spans_skipped: int = 0
    windows_processed: int = 0
    errors: list[str] = field(default_factory=list)


def attribute_costs_for_window(
    db: Session,
    team_id: UUID,
    start_time: datetime,
    end_time: datetime,
    cluster_name: Optional[str] = None,
) -> AttributionResult:
    """Cost every finished day in the window that has requests without a cost."""
    span = InferenceSpan
    day = func.date(span.started_at)
    waiting = select(day).where(
        span.team_id == team_id, span.started_at >= start_time, span.started_at < end_time, span.cost_usd.is_(None)
    )
    if cluster_name:
        waiting = waiting.where(span.cluster_name == cluster_name)
    today = datetime.now(timezone.utc).date()  # its bill and its requests are still arriving
    result = AttributionResult()
    for on in sorted(as_day(value) for value in db.scalars(waiting.distinct())):
        if on < today:
            _merge(result, attribute_costs_for_day(db, team_id, on, cluster_name))
    if result.spans_attributed:
        _maybe_publish_inference_alerts(db, team_id, start_time, end_time)
    return result


def _merge(total: AttributionResult, part: AttributionResult) -> None:
    total.spans_attributed += part.spans_attributed
    total.spans_skipped += part.spans_skipped
    total.windows_processed += part.windows_processed


def attribute_costs_for_day(
    db: Session, team_id: UUID, day: date, cluster_name: Optional[str] = None
) -> AttributionResult:
    """Write the cost of all of a day's requests, again if they had one: bills and requests can arrive late."""
    span = InferenceSpan
    result = AttributionResult()
    api = span_cost(db, team_id)
    rates = gpu_rates(db, team_id, day, day)
    of_day = in_days(team_id, day, day)
    if cluster_name:
        of_day = of_day & (span.cluster_name == cluster_name)

    def write(where: Any, cost: Any) -> int:
        updated = db.execute(
            update(span)
            .where(of_day, where)
            .values(cost_usd=cost, cost_per_1k_tokens=case((span.total_tokens > 0, cost / span.total_tokens * 1000)))
            .execution_options(synchronize_session=False)
        )
        return updated.rowcount

    db.flush()
    groups = db.execute(
        select(span.cluster_name, span.gpu_type, func.count(), func.count(case((span.duration_ms > 0, 1))))
        .where(of_day, ~api.is_api)
        .group_by(span.cluster_name, span.gpu_type)
    ).all()
    for cluster, gpu, count, timed in groups:
        result.windows_processed += 1
        rate = rates.get(span_key(day, cluster, gpu))
        if rate is None:
            logger.info("attribution: no GPU cost for team=%s cluster=%s day=%s; skipping", team_id, cluster, day)
            result.spans_skipped += count
            continue
        cost = span.duration_ms * func.coalesce(span.gpu_count, 1) * rate
        same = span.cluster_name.is_not_distinct_from(cluster) & span.gpu_type.is_not_distinct_from(gpu)
        result.spans_attributed += write(~api.is_api & same & (span.duration_ms > 0), cost)
        result.spans_skipped += count - timed
    result.spans_attributed += write(api.is_api, api.api_cost)
    db.expire_all()  # the rows changed behind the session's back
    return result


def _maybe_publish_inference_alerts(db: Session, team_id: UUID, start_time: datetime, end_time: datetime) -> None:
    """Publish INFERENCE_ALERT events for models whose cost_per_1k_tokens is 2x baseline."""
    try:
        from app.core.events import EventType, HelioxEvent, publish_event_sync

        current = db.execute(
            select(InferenceSpan.model_name, func.avg(InferenceSpan.cost_per_1k_tokens))
            .where(
                InferenceSpan.team_id == team_id,
                InferenceSpan.started_at >= start_time,
                InferenceSpan.started_at < end_time,
                InferenceSpan.cost_per_1k_tokens > 0,
            )
            .group_by(InferenceSpan.model_name)
        ).all()
        seven_days_ago = start_time - timedelta(days=7)

        for model_name, average in current:
            avg_current = float(average)

            # 7-day baseline from ModelCostSummary (cheapest historical average)
            baseline_row = db.execute(
                select(func.avg(ModelCostSummary.avg_cost_per_1k_tokens)).where(
                    ModelCostSummary.team_id == team_id,
                    ModelCostSummary.model_name == model_name,
                    ModelCostSummary.date >= seven_days_ago.date(),
                    ModelCostSummary.avg_cost_per_1k_tokens.isnot(None),
                )
            ).scalar_one_or_none()

            if not baseline_row or float(baseline_row) == 0:
                continue

            baseline = float(baseline_row)
            if avg_current > baseline * 2.0:
                publish_event_sync(
                    str(team_id),
                    HelioxEvent(
                        event_type=EventType.INFERENCE_ALERT,
                        team_id=str(team_id),
                        payload={
                            "model_name": model_name,
                            "avg_cost_per_1k_tokens": round(avg_current, 6),
                            "baseline_cost_per_1k_tokens": round(baseline, 6),
                            "multiple": round(avg_current / baseline, 2),
                            "message": (
                                f"{model_name} cost/1k tokens is " f"{avg_current/baseline:.1f}x above 7-day baseline."
                            ),
                        },
                    ),
                )
    except Exception as exc:
        logger.debug("inference attribution: SSE alert skipped — %s", exc)


def rollup_daily_summaries(
    db: Session,
    team_id: UUID,
    rollup_date: date,
) -> int:
    """Aggregate InferenceSpan rows for one day into ModelCostSummary.

    Returns the number of summary rows written/updated.
    """
    # Fetch all costed spans for the day
    spans_q = select(InferenceSpan).where(
        in_days(team_id, rollup_date, rollup_date),
        InferenceSpan.is_sample.is_(False),
    )
    spans: list[InferenceSpan] = list(db.execute(spans_q).scalars())

    if not spans:
        return 0

    # One row per model and cluster, as the table's unique key says
    groups: dict[tuple[str, str | None], list[InferenceSpan]] = defaultdict(list)
    for s in spans:
        groups[(s.model_name, s.cluster_name)].append(s)
    # Replaced as a whole: an upsert would add a second row for requests that name no cluster (NULL)
    db.execute(
        delete(ModelCostSummary)
        .where(ModelCostSummary.team_id == team_id, ModelCostSummary.date == rollup_date)
        .execution_options(synchronize_session=False)
    )

    written = 0
    for (model_name, cluster), group_spans in groups.items():
        costed = [s for s in group_spans if s.cost_usd is not None]
        # A span can stand for many requests: figures are per request
        requests = sum(s.request_count for s in group_spans)
        costs = [(s.cost_usd or 0.0) / s.request_count for s in costed]
        durations = [s.duration_ms / s.request_count for s in group_spans]
        token_costs_per_1k = [s.cost_per_1k_tokens for s in costed if s.cost_per_1k_tokens is not None]

        total_cost = sum(s.cost_usd or 0.0 for s in costed)
        avg_cost = total_cost / sum(s.request_count for s in costed) if costed else 0.0
        avg_dur = sum(s.duration_ms for s in group_spans) / requests

        # p99 — sort and pick 99th percentile index
        def _p99(values: list[float]) -> Optional[float]:
            if not values:
                return None
            s_vals = sorted(values)
            idx = max(0, int(len(s_vals) * 0.99) - 1)
            return s_vals[idx]

        p99_cost = _p99(costs) if costs else None
        p99_dur = _p99(durations)
        avg_1k = sum(token_costs_per_1k) / len(token_costs_per_1k) if token_costs_per_1k else None

        total_in = sum(s.input_tokens or 0 for s in group_spans)
        total_out = sum(s.output_tokens or 0 for s in group_spans)

        values = {
            "team_id": team_id,
            "model_name": model_name,
            "serving_framework": group_spans[0].serving_framework,
            "cluster_name": cluster,
            "date": rollup_date,
            "request_count": requests,
            "total_input_tokens": total_in,
            "total_output_tokens": total_out,
            "total_cost_usd": total_cost,
            "avg_cost_per_request": avg_cost,
            "avg_cost_per_1k_tokens": avg_1k,
            "p99_cost_per_request": p99_cost,
            "avg_duration_ms": avg_dur,
            "p99_duration_ms": p99_dur,
            "error_count": 0,
        }

        db.add(ModelCostSummary(**values))
        written += 1

    try:
        db.flush()
    except Exception as exc:
        logger.error("rollup: flush failed — %s", exc, exc_info=True)
        db.rollback()
        return 0

    logger.info("rollup: wrote %d summaries for team=%s date=%s", written, team_id, rollup_date)
    return written
