"""CoreWeave: GPU-hours from its FOCUS usage API, times the price per GPU-hour that the customer enters.

https://docs.coreweave.com/billing/focus-export-api: in the public preview the API has no amounts of money and
covers Kubernetes (CKS) usage. If an amount appears in a row later, it is used instead of the entered price.
"""

import logging
import re
from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, List, Optional, Tuple
from uuid import UUID

import httpx

from app.core.currency import refuse_other_currencies
from app.core.db import get_db
from app.core.gpu_names import card_in
from app.integrations.access import unhealthy
from app.integrations.base import (
    IntegrationBase,
    IntegrationConfigError,
    IntegrationHealthStatus,
    IntegrationProvider,
    IntegrationSyncError,
)
from app.integrations.daily_costs import DailyCosts, SyncProgress, save_daily_costs
from app.integrations.focus import FocusError, read_day
from app.integrations.registry import integration_registry

logger = logging.getLogger(__name__)

NAME = "coreweave"
URL = "https://api.coreweave.com/v1/billing/focus"
PAGE_SIZE = 1000
MAX_PAGES = 1000
PLANS = ("on-demand", "reservation", "spot", "flex-usage")

Prices = Dict[Tuple[str, str], Decimal]  # (GPU, plan or "") -> dollars per GPU-hour


def parse_prices(text: str) -> Prices:
    """Lines such as "h100 4.25" or "h100 reservation 2.10"."""
    prices: Prices = {}
    for line in filter(None, (part.strip() for part in re.split(r"[\n,;]", text or ""))):
        words = line.lower().replace("=", " ").replace("$", " ").split()
        plan = words[1] if len(words) == 3 else ""
        gpu = card_in(words[0]) or words[0]
        try:
            price = Decimal(words[-1])
        except InvalidOperation:
            price = Decimal(0)
        if len(words) not in (2, 3) or (plan and plan not in PLANS) or not price.is_finite() or price <= 0:
            raise ValueError(f'"{line[:60]}" is not a price. Write one per line, such as h100 4.25.')
        prices[(gpu, plan)] = price
    if not prices:
        raise ValueError("Enter at least one price per GPU-hour, such as h100 4.25.")
    return prices


class CoreWeaveIntegration(IntegrationBase):
    provider = IntegrationProvider.COREWEAVE
    display_name = "CoreWeave"
    description = "Import GPU-hours from CoreWeave, priced at your rates"
    required_config_fields = ["api_token", "gpu_hour_prices"]
    optional_config_fields: List[str] = []
    config_schema_fields = {
        "api_token": {"type": "string", "description": "API access token", "required": True, "secret": True},
        "gpu_hour_prices": {
            "type": "string",
            "description": "Your price per GPU-hour, one per line",
            "placeholder": "h100 4.25",
            "required": True,
        },
    }

    def validate_config(self, config: Dict[str, Any]) -> None:
        token = config.get("api_token")
        if not isinstance(token, str) or not re.fullmatch(r"[\x21-\x7e]+", token):
            raise IntegrationConfigError("Missing required field: api_token", provider=NAME, field="api_token")
        try:
            parse_prices(str(config.get("gpu_hour_prices") or ""))
        except ValueError as exc:
            raise IntegrationConfigError(str(exc), provider=NAME, field="gpu_hour_prices") from exc

    def _rows(self, start: date, end: date, pages: int = MAX_PAGES) -> List[Dict[str, Any]]:
        def at(day: date) -> str:
            return datetime.combine(day, time(0), tzinfo=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

        params = {
            "start_time": at(start),
            "end_time": at(end),
            "group_by": "capacity_plan",
            "format": "json",
            "page_size": str(PAGE_SIZE),
        }
        rows: List[Dict[str, Any]] = []
        with httpx.Client(timeout=60, headers={"Authorization": f"Bearer {self.config['api_token']}"}) as http:
            for _ in range(pages):
                response = http.get(URL, params=params)
                if response.status_code != 200:
                    raise _refused(response.status_code)
                try:
                    body = response.json()
                    rows += body["data"]
                    token = body.get("next_page_token")
                except (ValueError, KeyError, TypeError) as exc:
                    raise _error("CoreWeave's answer couldn't be read.", exc) from exc
                if not token:
                    return rows
                params["page_token"] = token
        if pages == MAX_PAGES:  # stopping here would import part of the usage as if it were all
            raise _error("CoreWeave sent more usage than Heliox reads in one sync.")
        return rows

    async def health(self) -> Dict[str, Any]:
        today = datetime.now(timezone.utc).date()
        try:
            rows = self._rows(today - timedelta(days=2), today, pages=5)
            missing = self._price(rows)[1]
        except httpx.HTTPError as exc:
            logger.warning("CoreWeave health check failed: %s", type(exc).__name__)
            return unhealthy("CoreWeave didn't answer. Try again in a moment.")
        except (IntegrationSyncError, FocusError) as exc:
            return unhealthy(str(exc))
        if missing:
            return unhealthy(_missing(missing), credentials_valid=True)
        return {
            "status": IntegrationHealthStatus.HEALTHY.value,
            "message": "Connected." if rows else "Connected. There was no usage in the last two days.",
            "details": {"credentials_valid": True},
        }

    def _price(self, rows: List[Dict[str, Any]]) -> Tuple[DailyCosts, List[str]]:
        """Dollars per day and GPU, and the GPUs that were used but have no price."""
        prices = parse_prices(self.config["gpu_hour_prices"])
        costs: DailyCosts = defaultdict(Decimal)
        missing = set()
        for row in rows:
            card = card_in(row.get("SkuId"))
            if row.get("ConsumedUnit") != "GPU-Hours":
                continue  # CPU, memory and addresses; GPU machines are counted by their GPU-hours
            gpu = card or (row.get("SkuId") or "unknown").lower()
            day, plan = read_day(row.get("ChargePeriodStart")), (row.get("x_CapacityPlan") or "").lower()
            amount = row.get("EffectiveCost") if row.get("EffectiveCost") is not None else row.get("BilledCost")
            if amount is not None:
                refuse_other_currencies(NAME, "This CoreWeave account", {row.get("BillingCurrency") or ""})
                costs[(day, gpu)] += Decimal(str(amount))
                continue
            hours = Decimal(str(row.get("PricingQuantity") or 0))
            price = prices.get((gpu, plan)) or prices.get((gpu, ""))
            if price is None and hours:
                missing.add(gpu)
            costs[(day, gpu)] += hours * (price or 0)
        return costs, sorted(missing)

    async def sync(self, team_id: str, progress: Optional[SyncProgress] = None) -> Dict[str, Any]:
        progress = progress or SyncProgress()
        window = progress.window()
        if window is None:
            return progress.up_to_date()
        start, end = window
        rows: List[Dict[str, Any]] = []
        try:
            first = start
            while first < end:  # the API answers at most 90 days at once
                until = min(first + timedelta(days=31), end)
                rows += self._rows(first, until)
                first = until
            costs, missing = self._price(rows)
        except (httpx.HTTPError, FocusError, InvalidOperation) as exc:
            raise _error("CoreWeave didn't answer as expected.", exc) from exc
        if missing:  # totals without them would look complete
            raise _error(_missing(missing) + " Nothing was imported.")
        db = next(get_db())
        try:
            return save_daily_costs(
                db,
                progress,
                team_id=UUID(team_id),
                provider=NAME,
                window=window,
                costs=costs,
                metrics={
                    "records_fetched": len(rows),
                    "records_saved": len(rows),
                    "records_skipped": 0,
                    "errors": [],
                },
            )
        finally:
            db.close()


def _missing(gpus: List[str]) -> str:
    return f"Enter your price per GPU-hour for {', '.join(gpu.upper() for gpu in gpus)}."


def _error(message: str, cause: Optional[Exception] = None, transient: bool = False) -> IntegrationSyncError:
    return IntegrationSyncError(message, provider=NAME, operation="sync", original_error=cause, transient=transient)


def _refused(status: int) -> IntegrationSyncError:
    if status == 401:
        return _error("CoreWeave doesn't accept this token. Create a new API access token.")
    if status == 403:
        return _error(
            "CoreWeave refused access. The token needs the Billing Viewer role, and CoreWeave support has to turn on "
            "the FOCUS export for your organization."
        )
    return _error(f"CoreWeave answered with an error (HTTP {status}).", transient=status == 429 or status >= 500)


integration_registry.register(IntegrationProvider.COREWEAVE, CoreWeaveIntegration)
