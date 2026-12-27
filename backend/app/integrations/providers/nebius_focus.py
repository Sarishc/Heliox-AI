"""Nebius: reads the FOCUS files that Nebius writes to an Object Storage bucket every hour.

https://docs.nebius.com/signup-billing/usage/export says that the files are CSV and arrive hourly. It doesn't
say how they are named or whether a file repeats earlier hours, so neither is relied on: files are read from
the newest to the oldest, and a charge that was seen already is not counted again.
"""

import gzip
import io
import logging
import re
from datetime import date, datetime, time, timezone
from typing import Any, Dict, Optional
from uuid import UUID

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from app.core.currency import refuse_other_currencies
from app.core.db import get_db
from app.integrations.access import unhealthy
from app.integrations.base import (
    IntegrationBase,
    IntegrationConfigError,
    IntegrationHealthStatus,
    IntegrationProvider,
    IntegrationSyncError,
)
from app.integrations.daily_costs import SyncProgress, save_daily_costs
from app.integrations.focus import Charges, FocusError, open_csv
from app.integrations.registry import integration_registry
from app.services.reservations import save_from_bill

logger = logging.getLogger(__name__)

NAME = "nebius"
MAX_BYTES = 1024**3  # of files in one sync, unpacked


class NebiusIntegration(IntegrationBase):
    provider = IntegrationProvider.NEBIUS
    display_name = "Nebius"
    description = "Import GPU costs from the FOCUS export in your Nebius bucket"
    required_config_fields = ["bucket", "region", "access_key_id", "secret_access_key"]
    optional_config_fields = ["prefix"]
    config_schema_fields = {
        "bucket": {"type": "string", "description": "Bucket of the periodic export", "required": True},
        "region": {
            "type": "string",
            "description": "Region of the bucket",
            "placeholder": "eu-north1",
            "required": True,
        },
        "access_key_id": {"type": "string", "description": "Key ID of a service account", "required": True},
        "secret_access_key": {"type": "string", "description": "Secret key", "required": True, "secret": True},
        "prefix": {"type": "string", "description": "Folder of the export, if any", "required": False},
    }

    def validate_config(self, config: Dict[str, Any]) -> None:
        for name in self.required_config_fields:
            if not str(config.get(name) or "").strip():
                raise IntegrationConfigError(f"Missing required field: {name}", provider=NAME, field=name)
        # The region is part of the host name that the key is sent to
        if not re.fullmatch(r"[a-z]{2}-[a-z]+\d{1,2}", config["region"]):
            raise IntegrationConfigError("region must look like eu-north1", provider=NAME, field="region")
        if not re.fullmatch(r"[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]", config["bucket"]):
            raise IntegrationConfigError("bucket must be a bucket name", provider=NAME, field="bucket")

    def _client(self) -> Any:
        return boto3.client(
            "s3",
            endpoint_url=f"https://storage.{self.config['region']}.nebius.cloud",
            region_name=self.config["region"],
            aws_access_key_id=self.config["access_key_id"],
            aws_secret_access_key=self.config["secret_access_key"],
            config=Config(connect_timeout=10, read_timeout=60, retries={"max_attempts": 3}),
        )

    def _files(self, client: Any, since: Optional[date] = None) -> list[Dict[str, Any]]:
        """The export's files, newest first. A file older than the first wanted day can't contain it."""
        first = datetime.combine(since, time(0), tzinfo=timezone.utc) if since else None
        prefix = (self.config.get("prefix") or "").strip().strip("/")
        pages = client.get_paginator("list_objects_v2").paginate(
            Bucket=self.config["bucket"], Prefix=f"{prefix}/" if prefix else ""
        )
        found = [
            item
            for page in pages
            for item in page.get("Contents", [])
            if item["Key"].lower().endswith((".csv", ".csv.gz")) and (first is None or item["LastModified"] >= first)
        ]
        return sorted(found, key=lambda item: (item["LastModified"], item["Key"]), reverse=True)

    async def health(self) -> Dict[str, Any]:
        """List the bucket and read the header of the newest file, as a sync does."""
        found = {"bucket": self.config["bucket"]}
        try:
            client = self._client()
            files = self._files(client)
            if not files:
                return unhealthy(
                    "Heliox can read the bucket, but found no CSV file in it. Turn on the periodic export in FOCUS "
                    "format in the Nebius console and check the folder. The first file can take an hour.",
                    credentials_valid=True,
                    **found,
                )
            open_csv(_Lines(client, self.config["bucket"], files[0]["Key"], budget=[MAX_BYTES]))
        except FocusError as exc:
            return unhealthy(f"{files[0]['Key']}: {exc}", credentials_valid=True, **found)
        except ClientError as exc:
            return unhealthy(_explain(exc), credentials_valid=_code(exc) == "AccessDenied", **found)
        except (BotoCoreError, OSError, UnicodeDecodeError) as exc:
            logger.warning("Nebius health check failed: %s", type(exc).__name__)
            return unhealthy("Nebius Object Storage didn't answer as expected. Try again in a moment.", **found)
        return {
            "status": IntegrationHealthStatus.HEALTHY.value,
            "message": f"Connected. The export has {len(files)} files.",
            "details": {"credentials_valid": True, "files": len(files), **found},
        }

    async def sync(self, team_id: str, progress: Optional[SyncProgress] = None) -> Dict[str, Any]:
        progress = progress or SyncProgress()
        window = progress.window()
        if window is None:
            return progress.up_to_date()
        start, end = window
        charges, budget = Charges(), [MAX_BYTES]
        try:
            client = self._client()
            files = self._files(client, since=start)
            if not files:
                raise IntegrationSyncError(
                    "The bucket has no new export files. Check that the periodic export is still on in Nebius.",
                    provider=NAME,
                    operation="sync",
                )
            for item in files:
                lines = _Lines(client, self.config["bucket"], item["Key"], budget)
                charges.add_file(open_csv(lines), first=start, end=end)
        except ClientError as exc:
            raise IntegrationSyncError(_explain(exc), provider=NAME, operation="sync", original_error=exc) from exc
        except (BotoCoreError, OSError, UnicodeDecodeError, FocusError) as exc:
            message = str(exc) if isinstance(exc, FocusError) else "Nebius Object Storage didn't answer as expected"
            raise IntegrationSyncError(message, provider=NAME, operation="sync", original_error=exc) from exc
        refuse_other_currencies(NAME, "This Nebius account", charges.currencies)
        costs = {(day, gpu): cost for (_, day, gpu), cost in charges.daily_costs().items()}
        db = next(get_db())
        try:
            save_from_bill(db, UUID(team_id), charges, before=end)
            return save_daily_costs(
                db,
                progress,
                team_id=UUID(team_id),
                provider=NAME,
                window=window,
                costs=costs,
                metrics={
                    "records_fetched": charges.rows,
                    "records_saved": charges.rows,
                    "records_skipped": 0,
                    "errors": [],
                    "files": len(files),
                    "left_out_usd": str(charges.left_out),
                },
            )
        finally:
            db.close()


class _Lines(io.TextIOWrapper):
    """The text of one file, read as it arrives. `budget` is shared by all files of a sync."""

    def __init__(self, client: Any, bucket: str, key: str, budget: list[int]):
        body = client.get_object(Bucket=bucket, Key=key)["Body"]
        raw = gzip.GzipFile(fileobj=body) if key.lower().endswith(".gz") else body
        super().__init__(io.BufferedReader(_Counted(raw, budget)), encoding="utf-8-sig", newline="")


class _Counted(io.RawIOBase):
    def __init__(self, raw: Any, budget: list[int]):
        self._raw, self._budget = raw, budget

    def readable(self) -> bool:
        return True

    def readinto(self, buffer: Any) -> int:
        data = self._raw.read(len(buffer))
        self._budget[0] -= len(data)
        if self._budget[0] < 0:
            raise FocusError("The export files of these days are larger than Heliox reads in one sync (1 GB).")
        buffer[: len(data)] = data
        return len(data)


def _code(error: ClientError) -> str:
    return error.response.get("Error", {}).get("Code", "")


def _explain(error: ClientError) -> str:
    code = _code(error)
    if code in ("InvalidAccessKeyId", "SignatureDoesNotMatch"):
        return "Nebius doesn't accept this key. Check the key ID and the secret key, or create a new one."
    if code == "AccessDenied":
        return "Nebius refused access. Give the service account the role storage.viewer on the bucket."
    if code == "NoSuchBucket":
        return "This bucket doesn't exist in this region. Check both."
    return f"Nebius Object Storage answered with an error ({code or 'unknown'})."


integration_registry.register(IntegrationProvider.NEBIUS, NebiusIntegration)
