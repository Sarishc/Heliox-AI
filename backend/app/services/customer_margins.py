"""Profit per customer: what each of the team's customers pays, less what serving them cost.

Costs come from `serving_costs`. Revenue is entered per customer and month; it is spread evenly over the
days of the month and holds for later months until a newer figure arrives. A customer with no revenue on
record for a day they were served gets no margin: a missing figure must not look like a loss.
"""

from calendar import monthrange
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Dict, List, Optional
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.customer_margin import CustomerRevenue
from app.models.inference import InferenceSpan
from app.services.gpu_cost_attribution import _daily_costs
from app.services.serving_costs import WEIGHT, as_day, gpu_rates, in_days, span_cost, span_key

THIN_MARGIN_PCT = 30.0


@dataclass
class ModelUse:
    model_name: str
    cost_usd: float = 0.0
    requests: int = 0


@dataclass
class CustomerMargin:
    customer_id: Optional[str]  # None: requests that name no customer
    name: str
    gpu_cost_usd: float = 0.0
    api_cost_usd: float = 0.0
    requests: int = 0
    tokens: int = 0
    revenue_usd: Optional[float] = None
    models: List[ModelUse] = field(default_factory=list)

    @property
    def cost_usd(self) -> float:
        return self.gpu_cost_usd + self.api_cost_usd

    @property
    def margin_usd(self) -> Optional[float]:
        return None if self.revenue_usd is None else self.revenue_usd - self.cost_usd

    @property
    def margin_pct(self) -> Optional[float]:
        if self.margin_usd is None or not self.revenue_usd:
            return None
        return self.margin_usd / self.revenue_usd * 100

    @property
    def status(self) -> str:
        if self.margin_usd is None:
            return "no_revenue"
        if self.margin_usd < 0:
            return "loss"
        return "thin" if self.margin_pct is not None and self.margin_pct < THIN_MARGIN_PCT else "healthy"


@dataclass
class MarginReport:
    customers: List[CustomerMargin]
    untagged: CustomerMargin
    gpu_spend_usd: float  # everything billed in the period, requests or not
    days_without_cost: int  # days with requests on own GPUs whose bill hasn't arrived

    @property
    def gpu_cost_usd(self) -> float:
        return sum(c.gpu_cost_usd for c in [*self.customers, self.untagged])

    @property
    def cost_usd(self) -> float:
        return sum(c.cost_usd for c in [*self.customers, self.untagged])

    @property
    def revenue_usd(self) -> float:
        return sum(c.revenue_usd or 0.0 for c in self.customers)


def _month(day: date) -> date:
    return day.replace(day=1)


def _revenue(months: Dict[date, float], start: date, end: date, first_served: Optional[date]) -> Optional[float]:
    """Revenue for [start, end]; None if the customer was served before the first month on record."""
    first = min(months)
    if first > end or (first_served and first_served < first):
        return None
    total, day = 0.0, start
    while day <= end:
        known = [month for month in months if month <= _month(day)]
        if known:
            total += months[max(known)] / monthrange(day.year, day.month)[1]
        day += timedelta(days=1)
    return total


def margin_report(db: Session, team_id: UUID, start: date, end: date) -> MarginReport:
    span = InferenceSpan
    api = span_cost(db, team_id)
    rates = gpu_rates(db, team_id, start, end)
    day = func.date(span.started_at)
    group = (day, span.cluster_name, span.gpu_type, span.customer_id, span.model_name, api.is_api)
    rows = db.execute(
        select(
            *group,
            func.sum(WEIGHT),
            func.sum(api.api_cost),
            func.sum(span.request_count),
            func.sum(func.coalesce(span.total_tokens, 0)),
        )
        .where(in_days(team_id, start, end))
        .group_by(*group)
    )

    found: Dict[Optional[str], CustomerMargin] = {}
    models: Dict[Optional[str], Dict[str, ModelUse]] = defaultdict(dict)
    first_served: Dict[Optional[str], date] = {}
    unbilled_days = set()
    for on, cluster, gpu, customer_id, model_name, is_api, weight, api_cost, requests, tokens in rows:
        served = as_day(on)
        customer = found.setdefault(customer_id, CustomerMargin(customer_id, customer_id or ""))
        cost = float(api_cost or 0) if is_api else 0.0
        if is_api:
            customer.api_cost_usd += cost
        else:
            rate = rates.get(span_key(served, cluster, gpu))
            if rate is None and weight:
                unbilled_days.add(served)
            cost = float(weight or 0) * (rate or 0.0)
            customer.gpu_cost_usd += cost
        customer.requests += int(requests or 0)
        customer.tokens += int(tokens or 0)
        first_served[customer_id] = min(served, first_served.get(customer_id, served))
        use = models[customer_id].setdefault(model_name, ModelUse(model_name))
        use.cost_usd += cost
        use.requests += int(requests or 0)

    paid: Dict[str, Dict[date, float]] = defaultdict(dict)
    entries = select(CustomerRevenue).where(CustomerRevenue.team_id == team_id, CustomerRevenue.month <= end)
    for entry in db.scalars(entries.order_by(CustomerRevenue.month)):
        paid[entry.customer_id][entry.month] = float(entry.revenue_usd)
        revenue = _revenue(paid[entry.customer_id], start, end, first_served.get(entry.customer_id))
        customer = found.setdefault(entry.customer_id, CustomerMargin(entry.customer_id, entry.customer_id))
        customer.revenue_usd = revenue
        customer.name = entry.customer_name or customer.name

    for customer_id, used in models.items():
        found[customer_id].models = sorted(used.values(), key=lambda m: (-m.cost_usd, m.model_name))
    untagged = found.pop(None, CustomerMargin(None, ""))
    # Gone customers: nothing served, nothing paid
    listed = [c for c in found.values() if c.requests or c.revenue_usd]
    # Losses first, then the thinnest margins; customers without revenue last
    listed.sort(key=lambda c: (c.margin_usd is None, c.margin_usd or 0.0, -c.cost_usd, c.name))
    return MarginReport(
        customers=listed,
        untagged=untagged,
        gpu_spend_usd=sum(_daily_costs(db, team_id, start, end).values()),
        days_without_cost=len(unbilled_days),
    )
