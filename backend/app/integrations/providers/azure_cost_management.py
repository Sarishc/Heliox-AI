"""Azure Cost Management integration for automatic cost ingestion."""

import asyncio
import logging
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Dict, List, Optional
from uuid import UUID

import httpx
from azure.core.exceptions import ClientAuthenticationError
from azure.identity import ClientSecretCredential

from app.core.db import get_db
from app.integrations.access import explain_azure, explain_azure_token, unhealthy
from app.integrations.base import (
    IntegrationBase,
    IntegrationConfigError,
    IntegrationProvider,
    IntegrationSyncError,
    IntegrationHealthStatus,
)
from app.core.currency import refuse_other_currencies
from app.core.gpu_names import azure_meter_gpu
from app.integrations.daily_costs import DailyCosts, SyncProgress, save_daily_costs
from app.integrations.registry import integration_registry

logger = logging.getLogger(__name__)

AZURE_MANAGEMENT_BASE = "https://management.azure.com"
COST_API_VERSION = "2024-08-01"
# Maximum seconds to honour a Retry-After header before giving up on a subscription
_MAX_RETRY_AFTER_SECONDS = 60


def _get_access_token(tenant_id: str, client_id: str, client_secret: str) -> str:
    """Get OAuth2 access token for Azure Management API."""
    credential = ClientSecretCredential(
        tenant_id=tenant_id,
        client_id=client_id,
        client_secret=client_secret,
    )
    token = credential.get_token("https://management.azure.com/.default")
    return token.token


def _map_azure_service_to_gpu_type(service_name: str) -> str:
    """Map Azure service name to GPU type for cost attribution."""
    name_lower = (service_name or "").lower()
    if "virtual machine" in name_lower or "vm" in name_lower or "compute" in name_lower:
        return "azure_vm"
    if "machine learning" in name_lower or "ml" in name_lower or "azure ml" in name_lower:
        return "azure_ml"
    if "container" in name_lower or "aks" in name_lower or "kubernetes" in name_lower:
        return "azure_aks"
    if "batch" in name_lower:
        return "azure_batch"
    return "azure_other"


def _azure_error(resp: httpx.Response) -> str:
    """Why Azure refused a cost query, short enough to show in the app."""
    if resp.status_code == 404:
        return "not found or Cost Management not available (404)"
    try:
        message = resp.json()["error"]["message"]
    except Exception:
        message = resp.text or str(resp.status_code)
    return str(message)[:100]


class AzureCostManagementIntegration(IntegrationBase):
    """
    Azure Cost Management integration.

    Pulls daily costs from Azure Cost Management Query API and imports them
    into Heliox cost_snapshots table. Supports:
    - One or more Azure subscriptions per connection
    - Incremental syncs (only fetch since last_sync_at)
    - Idempotent upserts (no duplicates)
    - 429 retry with Retry-After header respected
    - 401 token refresh and single retry

    Required configuration:
    - azure_tenant_id: Azure AD tenant ID (GUID)
    - azure_client_id: App registration client ID (GUID)
    - azure_client_secret: App registration client secret
    - subscription_ids: Comma-separated or list of subscription IDs (GUIDs)

    Optional configuration:
    - resource_group_filter: Restrict to a specific resource group (empty = all)
    """

    provider = IntegrationProvider.AZURE
    display_name = "Azure Cost Management"
    description = "Import GPU and infrastructure costs from Azure Cost Management API"

    required_config_fields = [
        "azure_tenant_id",
        "azure_client_id",
        "azure_client_secret",
        "subscription_ids",
    ]
    optional_config_fields = ["resource_group_filter"]

    config_schema_fields = {
        "azure_tenant_id": {
            "type": "string",
            "description": "Azure Active Directory tenant ID (Directory ID). Found in Azure Portal > Azure Active Directory > Properties",
            "placeholder": "xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx",
            "required": True,
            "secret": False,
        },
        "azure_client_id": {
            "type": "string",
            "description": "App registration (service principal) client ID. The app needs Cost Management Reader role on each subscription",
            "placeholder": "xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx",
            "required": True,
            "secret": False,
        },
        "azure_client_secret": {
            "type": "string",
            "description": "App registration client secret (from Azure Portal > App registrations > Certificates & secrets)",
            "placeholder": "your-client-secret",
            "required": True,
            "secret": True,
        },
        "subscription_ids": {
            "type": "string",
            "description": "Comma-separated Azure subscription IDs to sync. At least one required",
            "placeholder": "xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx,yyyyyyyy-yyyy-yyyy-yyyy-yyyyyyyyyyyy",
            "required": True,
            "secret": False,
        },
        "resource_group_filter": {
            "type": "string",
            "description": "Restrict cost data to a specific resource group name. Leave empty to include all resource groups",
            "placeholder": "my-ml-resource-group",
            "required": False,
            "secret": False,
        },
    }

    def __init__(self, config: Dict[str, Any]):
        super().__init__(config)
        self.tenant_id = config["azure_tenant_id"]
        self.client_id = config["azure_client_id"]
        self.client_secret = config["azure_client_secret"]
        sub_ids = config.get("subscription_ids", [])
        if isinstance(sub_ids, str):
            sub_ids = [x.strip() for x in sub_ids.split(",") if x.strip()]
        self.subscription_ids = sub_ids
        self.resource_group_filter = config.get("resource_group_filter", "")

    def validate_config(self, config: Dict[str, Any]) -> None:
        """
        Validate Azure configuration.

        Raises:
            IntegrationConfigError: If required fields are missing or malformed.
        """
        _provider = "azure"
        # NOTE: no early-return guard here — config must always be validated
        for field in self.required_config_fields:
            if field not in config or not config[field]:
                raise IntegrationConfigError(
                    f"Missing required field: {field}",
                    provider=_provider,
                    field=field,
                )

        tenant_id = config["azure_tenant_id"]
        if not isinstance(tenant_id, str) or len(tenant_id) < 10:
            raise IntegrationConfigError(
                "azure_tenant_id must be a valid Azure tenant ID (GUID)",
                provider=_provider,
                field="azure_tenant_id",
            )

        client_id = config["azure_client_id"]
        if not isinstance(client_id, str) or len(client_id) < 10:
            raise IntegrationConfigError(
                "azure_client_id must be a valid Azure client ID (GUID)",
                provider=_provider,
                field="azure_client_id",
            )

        client_secret = config["azure_client_secret"]
        if not isinstance(client_secret, str) or len(client_secret) < 10:
            raise IntegrationConfigError(
                "azure_client_secret must be a valid client secret",
                provider=_provider,
                field="azure_client_secret",
            )

        sub_ids = config.get("subscription_ids", [])
        if isinstance(sub_ids, str):
            sub_ids = [x.strip() for x in sub_ids.split(",") if x.strip()]
        if not sub_ids:
            raise IntegrationConfigError(
                "subscription_ids must contain at least one subscription ID",
                provider=_provider,
                field="subscription_ids",
            )
        for sub_id in sub_ids:
            if not sub_id or len(sub_id) != 36:
                raise IntegrationConfigError(
                    f"Invalid subscription ID format: {sub_id} (expected GUID, 36 characters)",
                    provider=_provider,
                    field="subscription_ids",
                )

        logger.debug("Azure Cost Management configuration validated successfully")

    def _get_token(self) -> str:
        """Get Azure access token using the configured service principal."""
        return _get_access_token(self.tenant_id, self.client_id, self.client_secret)

    async def health(self) -> Dict[str, Any]:
        """
        Check Azure Cost Management integration health.

        Tests the credentials, then a cost query on each subscription. Never raises — all exceptions are caught.
        """
        logger.debug("Checking Azure Cost Management integration health")
        try:
            try:
                token = self._get_token()
            except ClientAuthenticationError as e:
                logger.warning("Azure refused the credentials")
                return explain_azure_token(str(e))

            today = datetime.now(timezone.utc).date()
            # Every subscription, as a sync saves nothing when one of them fails
            async with httpx.AsyncClient(timeout=30.0) as client:
                for sub_id in self.subscription_ids:
                    resp = await self._query_subscription(client, sub_id, token, today - timedelta(days=1), today)
                    if resp.status_code == 401:
                        return unhealthy(
                            f"Azure didn't accept the credentials for subscription {sub_id}. Check that it belongs to "
                            "this tenant.",
                            credentials_valid=False,
                            api_reachable=True,
                            subscription_id=sub_id,
                        )
                    # Azure also answers 403 for a subscription that is turned off, for example
                    if resp.status_code == 403 and (not resp.text or "authoriz" in resp.text.lower()):
                        return explain_azure(sub_id, resp.text)
                    if resp.status_code == 429:
                        return unhealthy(
                            "Azure is limiting requests at the moment. Try again in a minute.",
                            credentials_valid=True,
                            api_reachable=True,
                            subscription_id=sub_id,
                        )
                    if resp.status_code != 200:
                        return unhealthy(
                            f"Azure refused subscription {sub_id}: {_azure_error(resp)}",
                            credentials_valid=True,
                            api_reachable=True,
                            subscription_id=sub_id,
                            status_code=resp.status_code,
                        )

            return {
                "status": IntegrationHealthStatus.HEALTHY.value,
                "message": "Azure Cost Management connection successful",
                "details": {
                    "credentials_valid": True,
                    "api_reachable": True,
                    "subscription_id": self.subscription_ids[0],
                    "subscriptions_count": len(self.subscription_ids),
                },
            }

        except Exception as e:
            logger.error("Azure health check failed: %s", e, exc_info=True)
            return {
                "status": IntegrationHealthStatus.UNHEALTHY.value,
                "message": f"Health check failed: {str(e)}",
                "details": {
                    "credentials_valid": False,
                    "api_reachable": False,
                    "error": str(e)[:200],
                },
            }

    async def _query_subscription(
        self,
        client: httpx.AsyncClient,
        sub_id: str,
        token: str,
        start_date,
        end_date,
        page_url: Optional[str] = None,
        by_meter: bool = True,
    ) -> httpx.Response:
        """
        POST a Cost Management query for one subscription (or `page_url`, its next page).

        `end_date` is not included, while Azure's own "to" day is.
        `by_meter` also asks for the meter subcategory, which names the GPU series; Azure takes two groupings.

        Handles:
        - 429: sleep for Retry-After seconds (capped at _MAX_RETRY_AFTER_SECONDS) then retry once
        - 401: refresh token and retry once (expired token mid-sync)
        """
        scope = f"/subscriptions/{sub_id}"
        url = f"{AZURE_MANAGEMENT_BASE}{scope}/providers/Microsoft.CostManagement/query"
        params = {"api-version": COST_API_VERSION}
        if page_url:
            if not page_url.startswith(f"{AZURE_MANAGEMENT_BASE}/"):  # the token goes with the request
                raise ValueError("Azure returned a next page on another host")
            url, params = page_url, None
        body = {
            "type": "Usage",
            "timeframe": "Custom",
            "timePeriod": {
                "from": start_date.isoformat(),
                "to": (end_date - timedelta(days=1)).isoformat(),
            },
            "dataset": {
                "granularity": "Daily",
                "aggregation": {"totalCost": {"name": "Cost", "function": "Sum"}},
                "grouping": [
                    {"type": "Dimension", "name": "ServiceName"},
                    {"type": "Dimension", "name": "MeterSubCategory" if by_meter else "Date"},
                ],
            },
        }
        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        }

        resp = await client.post(url, params=params, json=body, headers=headers)

        # 429 — rate limited: respect Retry-After and retry once
        if resp.status_code == 429:
            retry_after = int(resp.headers.get("Retry-After", "5"))
            retry_after = min(retry_after, _MAX_RETRY_AFTER_SECONDS)
            logger.warning(
                "Azure 429 rate limit on subscription %s — sleeping %ds (Retry-After)",
                sub_id,
                retry_after,
            )
            await asyncio.sleep(retry_after)
            resp = await client.post(url, params=params, json=body, headers=headers)

        # 401 — token may have expired mid-sync: refresh and retry once
        if resp.status_code == 401:
            logger.warning("Azure 401 on subscription %s — refreshing token and retrying", sub_id)
            fresh_token = self._get_token()
            headers["Authorization"] = f"Bearer {fresh_token}"
            resp = await client.post(url, params=params, json=body, headers=headers)

        return resp

    async def sync(self, team_id: str, progress: Optional[SyncProgress] = None) -> Dict[str, Any]:
        """
        Sync cost data from Azure Cost Management API.

        All subscriptions or none: if one fails, nothing is saved and the next sync fetches the same
        days again. Saving the rest would move the window on and lose that subscription's days.

        Raises:
            IntegrationSyncError: On unrecoverable failure.
        """
        logger.info("Starting Azure Cost Management sync for team %s", team_id)
        progress = progress or SyncProgress()
        window = progress.window()
        if window is None:
            logger.info("Nothing to sync for team %s: no day has finished since the last sync", team_id)
            return progress.up_to_date()
        start_date, end_date = window  # end_date itself is not included
        db = next(get_db())
        try:
            token = self._get_token()
            target_team_id = UUID(team_id)

            records_fetched = 0
            records_saved = 0
            records_skipped = 0
            errors: List[str] = []
            costs: DailyCosts = defaultdict(Decimal)
            metered = set()  # a service counts once a day, however many meters it has

            async with httpx.AsyncClient(timeout=60.0) as http_client:
                for sub_id in self.subscription_ids:
                    rows: List[Any] = []
                    response_columns: List[Dict[str, Any]] = []
                    page_url: Optional[str] = None
                    by_meter = True
                    while True:
                        resp = await self._query_subscription(
                            http_client, sub_id, token, start_date, end_date, page_url, by_meter
                        )
                        if resp.status_code == 400 and by_meter and page_url is None:
                            # Some kinds of account may not offer the meter: import the costs without GPU names
                            logger.warning(
                                "Azure refused to group subscription %s by meter: %s", sub_id, _azure_error(resp)
                            )
                            by_meter = False
                            continue
                        if resp.status_code != 200:
                            raise IntegrationSyncError(
                                f"Subscription {sub_id}: {_azure_error(resp)}",
                                provider="azure",
                                operation="sync",
                                transient=resp.status_code == 429 or resp.status_code >= 500,
                            )
                        properties = resp.json().get("properties", {})
                        rows.extend(properties.get("rows", []))
                        response_columns = response_columns or properties.get("columns", [])
                        page_url = properties.get("nextLink")
                        if not page_url:
                            break

                    # Azure lists the aggregation first and adds UsageDate and Currency itself, so
                    # the column order is not ours to assume: find every value by its column name.
                    columns = [str(c.get("name", "")).lower() for c in response_columns]
                    cost_idx = None
                    cost_is_usd = False
                    for name, is_usd in (("costusd", True), ("cost", False), ("pretaxcost", False)):
                        if name in columns:
                            cost_idx, cost_is_usd = columns.index(name), is_usd
                            break
                    if cost_idx is None:
                        raise IntegrationSyncError(
                            f"Subscription {sub_id}: response has no cost column", provider="azure", operation="sync"
                        )
                    date_idx = next((columns.index(n) for n in ("usagedate", "date") if n in columns), None)
                    service_idx = columns.index("servicename") if "servicename" in columns else None
                    currency_idx = columns.index("currency") if "currency" in columns else None
                    meter_idx = columns.index("metersubcategory") if "metersubcategory" in columns else None

                    for row in rows:
                        records_fetched += 1
                        if len(row) != len(columns):
                            records_skipped += 1
                            continue

                        try:
                            cost = Decimal(str(row[cost_idx]))
                        except Exception:
                            cost = Decimal("0")

                        if cost <= 0:
                            records_skipped += 1
                            continue

                        if not cost_is_usd and currency_idx is not None:
                            refuse_other_currencies("azure", f"Azure subscription {sub_id}", {row[currency_idx]})

                        service_name = str(row[service_idx]) if service_idx is not None else "Unknown"
                        date_val = row[date_idx] if date_idx is not None else None

                        if date_val is not None:
                            try:
                                s = str(date_val)
                                if len(s) == 8 and s.isdigit():
                                    snap_date = datetime.strptime(s, "%Y%m%d").date()
                                elif "T" in s:
                                    snap_date = datetime.strptime(s.split("T")[0][:10], "%Y-%m-%d").date()
                                else:
                                    snap_date = datetime.strptime(s[:10], "%Y-%m-%d").date()
                            except Exception:
                                snap_date = start_date
                        else:
                            snap_date = start_date

                        gpu = azure_meter_gpu(str(row[meter_idx])) if meter_idx is not None else None
                        gpu_type = gpu or _map_azure_service_to_gpu_type(service_name)

                        costs[(snap_date, gpu_type)] += cost
                        line = (sub_id, snap_date, service_name)
                        if not progress.is_correction(snap_date) and line not in metered:
                            metered.add(line)
                            records_saved += 1

            metrics = save_daily_costs(
                db,
                progress,
                team_id=target_team_id,
                provider="azure",
                window=window,
                costs=costs,
                metrics={
                    "records_fetched": records_fetched,
                    "records_saved": records_saved,
                    "records_skipped": records_skipped,
                    "errors": errors,
                    "subscriptions": self.subscription_ids,
                },
            )
            logger.info(
                "Azure sync completed: %d fetched, %d saved, %d skipped",
                records_fetched,
                records_saved,
                records_skipped,
            )
            return metrics

        except IntegrationSyncError:
            raise

        except Exception as e:
            logger.error("Azure sync failed: %s", e, exc_info=True)
            raise IntegrationSyncError(
                f"Azure sync failed: {e}",
                provider="azure",
                operation="sync",
                original_error=e,
            )

        finally:
            db.close()


# Register the integration
integration_registry.register(IntegrationProvider.AZURE, AzureCostManagementIntegration)
