"""GCP BigQuery billing integration for automatic cost ingestion."""

import json
import logging
from collections import defaultdict
from decimal import Decimal
from typing import Any, Dict, List, Optional
from uuid import UUID

from google.auth.exceptions import RefreshError
from google.cloud import bigquery
from google.oauth2 import service_account
from google.api_core.exceptions import BadRequest, Forbidden, GoogleAPIError, NotFound

from app.core.db import get_db
from app.integrations.access import explain_gcp, unhealthy
from app.integrations.base import (
    IntegrationBase,
    IntegrationConfigError,
    IntegrationProvider,
    IntegrationSyncError,
    IntegrationHealthStatus,
)
from app.integrations.daily_costs import DailyCosts, SyncProgress, save_daily_costs
from app.integrations.registry import integration_registry

logger = logging.getLogger(__name__)


class GCPBillingBigQueryIntegration(IntegrationBase):
    """
    GCP BigQuery billing integration.

    Pulls daily costs from GCP BigQuery billing export and imports them
    into Heliox cost_snapshots table. Supports:
    - Multiple GCP projects
    - Label-based team mapping (e.g., "team" label)
    - Incremental syncs (only fetch since last_sync_at)
    - Idempotent upserts (no duplicates)

    Required configuration:
    - gcp_project_id: GCP project ID where BigQuery dataset exists
    - bigquery_dataset: BigQuery dataset name (e.g., billing_export)
    - service_account_json: Service account JSON key (full JSON string)

    Optional configuration:
    - billing_export_table: Table name (default: gcp_billing_export_v1)
    """

    provider = IntegrationProvider.GCP_BILLING_BIGQUERY
    display_name = "GCP BigQuery Billing"
    description = "Import GPU and infrastructure costs from GCP BigQuery billing export"

    required_config_fields = [
        "gcp_project_id",
        "bigquery_dataset",
        "service_account_json",
    ]
    optional_config_fields = ["billing_export_table"]

    config_schema_fields = {
        "gcp_project_id": {
            "type": "string",
            "description": "GCP project ID where your BigQuery billing export dataset lives",
            "placeholder": "my-gcp-project-123",
            "required": True,
            "secret": False,
        },
        "bigquery_dataset": {
            "type": "string",
            "description": "BigQuery dataset name containing the billing export table",
            "placeholder": "billing_export",
            "required": True,
            "secret": False,
        },
        "service_account_json": {
            "type": "string",
            "description": (
                "Full service account JSON key. The service account requires BigQuery Data Viewer on the billing "
                "dataset and BigQuery Job User on the project. Paste the entire JSON object."
            ),
            "placeholder": '{"type":"service_account","project_id":"..."}',
            "required": True,
            "secret": True,
        },
        "billing_export_table": {
            "type": "string",
            "description": "Table name for the billing export (default: gcp_billing_export_v1)",
            "placeholder": "gcp_billing_export_v1",
            "required": False,
            "secret": False,
        },
    }

    def __init__(self, config: Dict[str, Any]):
        super().__init__(config)
        self.gcp_project_id = config["gcp_project_id"]
        self.bigquery_dataset = config["bigquery_dataset"]
        self.billing_export_table = config.get("billing_export_table", "gcp_billing_export_v1")
        if isinstance(config["service_account_json"], str):
            self.service_account_info = json.loads(config["service_account_json"])
        else:
            self.service_account_info = config["service_account_json"]

    def validate_config(self, config: Dict[str, Any]) -> None:
        """
        Validate GCP configuration.

        Raises:
            IntegrationConfigError: If required fields are missing or malformed.
        """
        _provider = "gcp_billing_bigquery"
        for field in self.required_config_fields:
            if field not in config or not config[field]:
                raise IntegrationConfigError(
                    f"Missing required field: {field}",
                    provider=_provider,
                    field=field,
                )

        project_id = config["gcp_project_id"]
        if not isinstance(project_id, str) or len(project_id) < 6:
            raise IntegrationConfigError(
                "gcp_project_id must be a valid GCP project ID (6-30 characters)",
                provider=_provider,
                field="gcp_project_id",
            )

        dataset = config["bigquery_dataset"]
        if not isinstance(dataset, str) or len(dataset) < 1:
            raise IntegrationConfigError(
                "bigquery_dataset must be a valid BigQuery dataset name",
                provider=_provider,
                field="bigquery_dataset",
            )

        # Validate service account JSON structure
        try:
            if isinstance(config["service_account_json"], str):
                sa_info = json.loads(config["service_account_json"])
            else:
                sa_info = config["service_account_json"]
        except json.JSONDecodeError as e:
            raise IntegrationConfigError(
                f"service_account_json is not valid JSON: {e}",
                provider=_provider,
                field="service_account_json",
            )

        required_sa_fields = [
            "type",
            "project_id",
            "private_key_id",
            "private_key",
            "client_email",
        ]
        for field in required_sa_fields:
            if field not in sa_info:
                raise IntegrationConfigError(
                    f"service_account_json missing required field: {field}",
                    provider=_provider,
                    field="service_account_json",
                )

        if sa_info.get("type") != "service_account":
            raise IntegrationConfigError(
                "service_account_json must have type: service_account",
                provider=_provider,
                field="service_account_json",
            )

        logger.debug("GCP BigQuery billing configuration validated successfully")

    def _get_bigquery_client(self) -> bigquery.Client:
        """Create BigQuery client using service account credentials."""
        credentials = service_account.Credentials.from_service_account_info(
            self.service_account_info,
            scopes=["https://www.googleapis.com/auth/bigquery"],
        )
        return bigquery.Client(credentials=credentials, project=self.gcp_project_id)

    async def health(self) -> Dict[str, Any]:
        """
        Check GCP BigQuery integration health.

        Tests: credentials → dataset exists → table exists → can query.
        Never raises — all exceptions are caught.
        """
        logger.debug("Checking GCP BigQuery billing integration health")
        try:
            client = self._get_bigquery_client()
            dataset_ref = f"{self.gcp_project_id}.{self.bigquery_dataset}"

            table_ref = f"{dataset_ref}.{self.billing_export_table}"
            account = self.service_account_info.get("client_email", "unknown")
            found = {
                "project_id": self.gcp_project_id,
                "dataset": self.bigquery_dataset,
                "table": self.billing_export_table,
                "service_account": account,
            }

            # The calls of a sync, each with the permission it needs
            needed = "bigquery.datasets.get"
            try:
                client.get_dataset(dataset_ref)
                needed = "bigquery.tables.get"
                table = client.get_table(table_ref)
                needed = "bigquery.jobs.create"
                job = client.query(f"SELECT COUNT(*) as count FROM `{table_ref}` LIMIT 1")
                needed = "bigquery.tables.getData"
                list(job.result())
            except Forbidden as e:
                logger.warning("GCP refused %s", needed)
                return explain_gcp(needed, account, self.gcp_project_id, self.bigquery_dataset, str(e))
            except NotFound:
                if needed == "bigquery.datasets.get":
                    return unhealthy(
                        f"Dataset '{self.bigquery_dataset}' wasn't found in project '{self.gcp_project_id}'. "
                        "Check both names.",
                        credentials_valid=True,
                        dataset_exists=False,
                        **found,
                    )
                return unhealthy(
                    f"Table '{self.billing_export_table}' wasn't found in dataset '{self.bigquery_dataset}'. Check "
                    "its name, and that Cloud Billing export to BigQuery is turned on.",
                    credentials_valid=True,
                    dataset_exists=True,
                    table_exists=False,
                    **found,
                )

            return {
                "status": IntegrationHealthStatus.HEALTHY.value,
                "message": "GCP BigQuery billing connection successful",
                "details": {
                    "credentials_valid": True,
                    "dataset_exists": True,
                    "table_exists": True,
                    "can_query": True,
                    "table_rows": table.num_rows,
                    **found,
                },
            }

        except RefreshError:
            logger.warning("Google refused the service account key")
            return unhealthy(
                "Google doesn't accept this service account key. It may have been deleted or turned off; create a "
                "new one.",
                credentials_valid=False,
            )

        except BadRequest as e:
            logger.error("GCP bad request: %s", e)
            return {
                "status": IntegrationHealthStatus.UNHEALTHY.value,
                "message": f"Invalid request: {str(e)}",
                "details": {
                    "credentials_valid": True,
                    "error": "BadRequest",
                    "error_message": str(e),
                },
            }

        except GoogleAPIError as e:
            logger.error("GCP API error: %s", e)
            return {
                "status": IntegrationHealthStatus.UNHEALTHY.value,
                "message": f"GCP API error: {str(e)}",
                "details": {
                    "credentials_valid": False,
                    "error": e.__class__.__name__,
                    "error_message": str(e),
                },
            }

        except Exception as e:
            logger.error("Unexpected error in GCP health check: %s", e, exc_info=True)
            return {
                "status": IntegrationHealthStatus.UNHEALTHY.value,
                "message": f"Health check failed: {str(e)}",
                "details": {"error": e.__class__.__name__, "error_message": str(e)},
            }

    async def sync(self, team_id: str, progress: Optional[SyncProgress] = None) -> Dict[str, Any]:
        """
        Sync cost data from GCP BigQuery billing export.

        Raises:
            IntegrationSyncError: On unrecoverable API or BigQuery failure.
        """
        logger.info("Starting GCP BigQuery billing sync for team %s", team_id)
        progress = progress or SyncProgress()
        window = progress.window()
        if window is None:
            logger.info("Nothing to sync for team %s: no day has finished since the last sync", team_id)
            return progress.up_to_date()
        start_date, end_date = window  # end_date itself is not included
        db = next(get_db())
        try:
            table_ref = f"{self.gcp_project_id}.{self.bigquery_dataset}.{self.billing_export_table}"

            query = f"""
                SELECT
                    DATE(usage_start_time) as usage_date,
                    service.description as service_name,
                    project.id as project_id,
                    SUM(cost) as total_cost
                FROM `{table_ref}`
                WHERE DATE(usage_start_time) >= @start_date
                  AND DATE(usage_start_time) < @end_date
                  AND cost > 0
                GROUP BY usage_date, service_name, project_id
                ORDER BY usage_date DESC
            """

            job_config = bigquery.QueryJobConfig(
                query_parameters=[
                    bigquery.ScalarQueryParameter("start_date", "DATE", start_date),
                    bigquery.ScalarQueryParameter("end_date", "DATE", end_date),
                ]
            )

            target_team_id = UUID(team_id)  # costs always belong to the team that owns the connection
            client = self._get_bigquery_client()
            logger.debug("Executing BigQuery billing query")
            results = client.query(query, job_config=job_config).result()

            records_fetched = 0
            records_saved = 0
            records_skipped = 0
            errors: List[str] = []
            costs: DailyCosts = defaultdict(Decimal)

            for row in results:
                records_fetched += 1
                usage_date = row.usage_date
                service_name = row.service_name or "Unknown"
                total_cost = Decimal(str(row.total_cost))

                if total_cost <= 0:
                    records_skipped += 1
                    continue

                service_lower = service_name.lower()
                if "compute engine" in service_lower:
                    gpu_type = "compute-engine"
                elif "vertex ai" in service_lower or "ai platform" in service_lower:
                    gpu_type = "vertex-ai"
                elif "gke" in service_lower or "kubernetes" in service_lower:
                    gpu_type = "gke"
                else:
                    gpu_type = "unknown"

                costs[(usage_date, gpu_type)] += total_cost
                if not progress.is_correction(usage_date):  # these rows are metered, so each counts once
                    records_saved += 1

            metrics = save_daily_costs(
                db,
                progress,
                team_id=target_team_id,
                provider="gcp",
                window=window,
                costs=costs,
                metrics={
                    "records_fetched": records_fetched,
                    "records_saved": records_saved,
                    "records_skipped": records_skipped,
                    "errors": errors,
                    "project_id": self.gcp_project_id,
                },
            )
            logger.info(
                "GCP sync completed: %d fetched, %d saved, %d skipped",
                records_fetched,
                records_saved,
                records_skipped,
            )
            return metrics

        except GoogleAPIError as e:
            logger.error("GCP BigQuery sync failed: %s", e, exc_info=True)
            raise IntegrationSyncError(
                f"GCP API error: {e}",
                provider="gcp_billing_bigquery",
                operation="sync",
                original_error=e,
            )

        except IntegrationSyncError:
            raise

        except Exception as e:
            logger.error("GCP sync failed: %s", e, exc_info=True)
            raise IntegrationSyncError(
                f"GCP sync failed: {e}",
                provider="gcp_billing_bigquery",
                operation="sync",
                original_error=e,
            )

        finally:
            db.close()


# Register the integration
integration_registry.register(IntegrationProvider.GCP_BILLING_BIGQUERY, GCPBillingBigQueryIntegration)
