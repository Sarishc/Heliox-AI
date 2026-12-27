"""What each AI request cost: the one place this is computed.

A request is paid for in one of two ways:
- API models: the cost the caller sent with it, or its tokens times the price the team entered for the model.
- Models on the team's own GPUs: a share of the day's bill for those GPUs, by request seconds x GPUs.

Each day's bill for a (provider, GPU type) is shared out once between all requests that ran on it, whatever
order or batches they arrived in, so costs of requests never add up to more than the bill. If jobs say that
part of those GPUs' time went to other work than inference, that part is left out first.

Requests that don't name a GPU type (or a provider) share the bills of every GPU type (or provider) they
could have used, in proportion to those bills.
"""

from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Dict, Iterable, NamedTuple, Optional, Tuple
from uuid import UUID

from sqlalchemy import Float, and_, case, cast, func, select
from sqlalchemy.orm import Session

from app.models.customer_margin import ModelPrice
from app.models.inference import InferenceSpan
from app.services.gpu_cost_attribution import Key, _daily_costs, job_hours_by_day, resource_key

SERVING_JOBS = {"inference", "serving"}

WEIGHT = InferenceSpan.duration_ms * func.coalesce(InferenceSpan.gpu_count, 1)


class SpanCost(NamedTuple):
    is_api: Any  # SQL condition: paid per call, not with GPU time
    api_cost: Any  # SQL value: what the call cost, 0 for requests on own GPUs


def span_cost(db: Session, team_id: UUID) -> SpanCost:
    """SQL for the API side of a span's cost, with the team's prices written in."""
    prices = db.query(ModelPrice).filter(ModelPrice.team_id == team_id).all()
    whens = [
        (
            InferenceSpan.model_name == price.model_name,
            (
                func.coalesce(InferenceSpan.input_tokens, 0) * float(price.input_usd_per_million)
                + func.coalesce(InferenceSpan.output_tokens, 0) * float(price.output_usd_per_million)
            )
            / 1_000_000.0,
        )
        for price in prices
    ]
    by_tokens: Any = case(*whens, else_=0.0) if whens else 0.0
    return SpanCost(
        is_api=InferenceSpan.api_cost_usd.isnot(None)
        | InferenceSpan.model_name.in_([price.model_name for price in prices]),
        api_cost=cast(func.coalesce(InferenceSpan.api_cost_usd, by_tokens), Float),
    )


def as_day(value: Any) -> date:
    return value if isinstance(value, date) else date.fromisoformat(value)  # SQLite gives text


def in_days(team_id: UUID, start: date, end: date):
    """The team's spans that started in [start, end], in UTC."""
    return and_(
        InferenceSpan.team_id == team_id,
        InferenceSpan.started_at >= datetime.combine(start, time.min, tzinfo=timezone.utc),
        InferenceSpan.started_at < datetime.combine(end + timedelta(days=1), time.min, tzinfo=timezone.utc),
    )


def serving_bills(db: Session, team_id: UUID, start: date, end: date) -> Dict[Key, float]:
    """Each day's bill per provider and GPU type, less the part that jobs say went to other work."""
    serving: Dict[Key, float] = defaultdict(float)
    all_work: Dict[Key, float] = defaultdict(float)
    for key, job, hours in job_hours_by_day(db, team_id, start, end):
        all_work[key] += hours
        if (job.job_type or "").lower() in SERVING_JOBS:
            serving[key] += hours
    return {
        key: cost * (serving[key] / all_work[key] if serving.get(key) else 1.0)
        for key, cost in _daily_costs(db, team_id, start, end).items()
    }


def cost_per_weight(bills: Dict[Key, float], weights: Dict[Key, float]) -> Dict[Key, float]:
    """USD per unit of weight for each (day, provider, GPU type) requests name; "" means they don't say."""
    by_day: Dict[date, Dict[Tuple[str, str], float]] = defaultdict(dict)
    for (day, provider, gpu), weight in weights.items():
        if weight > 0:
            by_day[day][(provider, gpu)] = weight
    bills_by_day: Dict[date, Dict[Tuple[str, str], float]] = defaultdict(dict)
    for (day, provider, gpu), bill in bills.items():
        if bill > 0:
            bills_by_day[day][(provider, gpu)] = bill

    rates: Dict[Key, float] = defaultdict(float)
    for day, groups in by_day.items():
        day_bills = bills_by_day.get(day, {})

        def could_use(group: Tuple[str, str]) -> Iterable[Tuple[str, str]]:
            return [b for b in day_bills if group[0] in ("", b[0]) and group[1] in ("", b[1])]

        # A group's weight, spread over the bills it could have used
        on_bill: Dict[Tuple[str, str], Dict[Tuple[str, str], float]] = defaultdict(dict)
        for group, weight in groups.items():
            candidates = could_use(group)
            total = sum(day_bills[b] for b in candidates)
            for b in candidates:
                on_bill[b][group] = weight * day_bills[b] / total
        for b, shares in on_bill.items():
            total = sum(shares.values())
            for group, share in shares.items():
                rates[(day, *group)] += day_bills[b] * share / total / groups[group]
    return dict(rates)


def span_key(day: date, cluster_name: Optional[str], gpu_type: Optional[str]) -> Key:
    return (day, *resource_key(cluster_name, gpu_type))


def gpu_rates(db: Session, team_id: UUID, start: date, end: date) -> Dict[Key, float]:
    """USD per request millisecond x GPU on each day, for each provider and GPU type that requests name."""
    day = func.date(InferenceSpan.started_at)
    rows = db.execute(
        select(day, InferenceSpan.cluster_name, InferenceSpan.gpu_type, func.sum(WEIGHT))
        .where(in_days(team_id, start, end), ~span_cost(db, team_id).is_api)
        .group_by(day, InferenceSpan.cluster_name, InferenceSpan.gpu_type)
    )
    weights: Dict[Key, float] = defaultdict(float)
    for on, cluster, gpu, weight in rows:
        weights[span_key(as_day(on), cluster, gpu)] += float(weight or 0)
    return cost_per_weight(serving_bills(db, team_id, start, end), weights)
