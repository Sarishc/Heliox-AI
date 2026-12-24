"""Cost ingestion service for processing and storing cost data."""

import csv
import io
import json
import logging
from datetime import date as date_type
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from uuid import UUID

from pydantic import BaseModel, Field, ValidationError, field_validator
from sqlalchemy import select
from sqlalchemy.exc import OperationalError, SQLAlchemyError
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.currency import REFUSED, UsdOnly
from app.models.cost import CostSnapshot
from app.services.activation import record as record_activation
from app.services.sample_data import clear_sample_data

logger = logging.getLogger(__name__)


def _reason(error: Exception) -> str:
    """Why a record was refused, for the caller. A database error names SQL and values: those stay in the log."""
    return "the database could not store this record" if isinstance(error, SQLAlchemyError) else str(error)


class CostDataRecord(BaseModel):
    """Schema for validating individual cost data records."""

    team_id: Optional[str] = Field(
        None,
        description="Team ID that owns this cost record (required in multi-tenant mode)",
    )
    date: date_type = Field(..., description="Date of the cost snapshot")
    provider: str = Field(..., min_length=1, max_length=100, description="Cloud provider")
    gpu_type: str = Field(..., min_length=1, max_length=100, description="GPU type")
    cost_usd: Decimal = Field(..., gt=0, description="Cost in USD")
    currency: UsdOnly = "USD"

    @field_validator("cost_usd")
    @classmethod
    def validate_cost(cls, v: Decimal) -> Decimal:
        """Validate and round cost to 2 decimal places."""
        if v <= 0:
            raise ValueError("Cost must be positive")
        return round(v, 2)


class CostExport(BaseModel):
    """Schema for validating the entire cost export file."""

    export_metadata: Optional[Dict] = Field(None, description="Export metadata")
    cost_data: List[CostDataRecord] = Field(..., min_length=1, description="List of cost records")


MAX_COST_USD = Decimal("10000000000")  # cost_snapshots.cost_usd is Numeric(12, 2)


class CsvRowError(BaseModel):
    """One CSV row that was rejected, with the reason."""

    row: int
    reason: str


class IngestionResult(BaseModel):
    """Result of cost ingestion operation."""

    total_records: int
    inserted: int
    updated: int
    failed: int
    errors: List[str] = Field(default_factory=list)


class CostIngestionService:
    """
    Service for ingesting cost data into the database.

    Handles:
    - Loading and validating cost data from JSON
    - Normalizing provider and GPU type strings
    - Idempotent upsert operations (based on date, provider, gpu_type)
    - Error handling and logging
    """

    def __init__(self, db: Session):
        """
        Initialize the cost ingestion service.

        Args:
            db: SQLAlchemy database session
        """
        self.db = db
        self._sample_cleared: set[UUID] = set()

    @staticmethod
    def load_mock_data(file_path: Optional[Path] = None) -> CostExport:
        """
        Load and validate mock cost data from JSON file.

        Args:
            file_path: Path to JSON file. If None, uses default mock data location.

        Returns:
            Validated CostExport object

        Raises:
            FileNotFoundError: If the file doesn't exist
            json.JSONDecodeError: If the file contains invalid JSON
            ValidationError: If the data doesn't match the expected schema
        """
        if file_path is None:
            # Default to mock data file in app/data/
            file_path = Path(__file__).parent.parent / "data" / "mock_cost_export.json"

        logger.info(f"Loading cost data from: {file_path}")

        if not file_path.exists():
            raise FileNotFoundError(f"Cost data file not found: {file_path}")

        try:
            with open(file_path, "r") as f:
                data = json.load(f)
        except json.JSONDecodeError as e:
            logger.error(f"Invalid JSON in cost data file: {e}")
            raise

        try:
            cost_export = CostExport(**data)
            logger.info(f"Successfully loaded {len(cost_export.cost_data)} cost records")
            return cost_export
        except ValidationError as e:
            logger.error(f"Cost data validation failed: {e}")
            raise

    @staticmethod
    def _resolve_team_id(record_team_id: Optional[str], default_team_id: Optional[str]) -> UUID:
        """Resolve team_id for ingestion, enforcing required values."""
        team_id_value = record_team_id or default_team_id
        if record_team_id and default_team_id and record_team_id != default_team_id:
            raise ValueError("Record team_id does not match requested team_id")
        if not team_id_value:
            raise ValueError("team_id is required for cost ingestion")
        try:
            return UUID(team_id_value)
        except ValueError:
            raise ValueError("team_id must be a valid UUID")

    @staticmethod
    def normalize_record(record: CostDataRecord, default_team_id: Optional[str] = None) -> Dict:
        """
        Normalize a cost data record.

        Normalization includes:
        - Lowercasing provider and gpu_type for consistency
        - Ensuring cost is rounded to 2 decimal places

        Args:
            record: Cost data record to normalize

        Returns:
            Dictionary with normalized data
        """
        team_id = CostIngestionService._resolve_team_id(record.team_id, default_team_id)

        return {
            "team_id": team_id,
            "date": record.date,
            "provider": record.provider.lower().strip(),
            "gpu_type": record.gpu_type.lower().strip(),
            "cost_usd": round(record.cost_usd, 2),
        }

    def upsert_cost_snapshot(self, normalized_data: Dict) -> str:
        """
        Upsert a cost snapshot record.

        Uses PostgreSQL's ON CONFLICT DO UPDATE for idempotent inserts.
        If a record with the same (date, provider, gpu_type) exists, updates the cost.

        Args:
            normalized_data: Normalized cost data dictionary

        Returns:
            "inserted" or "updated" to indicate the operation performed

        Raises:
            Exception: If database operation fails
        """
        # Once per team and upload: the lock it takes lasts until the commit
        if normalized_data["team_id"] not in self._sample_cleared:
            clear_sample_data(self.db, normalized_data["team_id"])
            self._sample_cleared.add(normalized_data["team_id"])

        # PostgreSQL upsert statement
        stmt = insert(CostSnapshot).values(**normalized_data)

        # Define what to do on conflict (when record already exists)
        # Update the cost_usd and updated_at timestamp
        stmt = stmt.on_conflict_do_update(
            index_elements=["team_id", "date", "provider", "gpu_type"],
            set_={
                "cost_usd": stmt.excluded.cost_usd,
                "updated_at": stmt.excluded.updated_at,
            },
        )

        # Check if record existed before upsert to determine if insert or update
        existing = self.db.execute(
            select(CostSnapshot).where(
                CostSnapshot.team_id == normalized_data["team_id"],
                CostSnapshot.date == normalized_data["date"],
                CostSnapshot.provider == normalized_data["provider"],
                CostSnapshot.gpu_type == normalized_data["gpu_type"],
            )
        ).first()

        # Execute the upsert
        try:
            # A refused row must not cancel the other rows of this upload, which share the transaction
            with self.db.begin_nested():
                self.db.execute(stmt)
        except OperationalError:
            # SQLite fallback (no ON CONFLICT with PG insert)
            if existing:
                existing.cost_usd = normalized_data["cost_usd"]
            else:
                self.db.add(CostSnapshot(**normalized_data))

        record_activation(self.db, normalized_data["team_id"], "first_data")
        return "updated" if existing else "inserted"

    @staticmethod
    def parse_csv_rows(csv_content: str) -> Tuple[List[Tuple[int, CostDataRecord]], List[CsvRowError]]:
        """
        Parse CSV content into valid records and per-row rejections (HLX-081).

        Never raises for a bad data row; only a missing or invalid header raises ValueError.
        Row numbers are file lines (the header is row 1).
        """
        records, messages, rows = CostIngestionService._parse_csv(csv_content)
        rejected: List[CsvRowError] = []
        for message in messages:
            prefix, _, reason = message.partition(": ")
            rejected.append(CsvRowError(row=int(prefix.removeprefix("Row ")), reason=reason))
        # A later row for the same (date, provider, GPU type) would silently overwrite the earlier one.
        kept: List[Tuple[int, CostDataRecord]] = []
        first_row: Dict[Tuple, int] = {}
        for row, record in zip(rows, records):
            key = (record.date, record.provider.lower().strip(), record.gpu_type.lower().strip(), record.team_id)
            if key in first_row:
                rejected.append(CsvRowError(row=row, reason=f"Duplicate of row {first_row[key]}"))
                continue
            first_row[key] = row
            kept.append((row, record))
        rejected.sort(key=lambda r: r.row)
        return kept, rejected

    @staticmethod
    def parse_csv_file(csv_content: str) -> List[CostDataRecord]:
        """
        Parse CSV content and return list of validated CostDataRecord objects.

        Expected CSV format:
        - Header row: date,provider,gpu_type,cost_usd[,team_id][,currency]; only USD is accepted
        - Data rows: YYYY-MM-DD,<provider>,<gpu_type>,<decimal>[,<team_id>]

        Args:
            csv_content: CSV file content as string

        Returns:
            List of validated CostDataRecord objects

        Raises:
            ValueError: If CSV format is invalid or data validation fails
        """
        records, errors, _rows = CostIngestionService._parse_csv(csv_content)

        if errors and not records:
            # If we have errors and no valid records, raise with all errors
            raise ValueError(f"CSV parsing failed with {len(errors)} error(s). " f"First error: {errors[0]}")

        if not records:
            raise ValueError("CSV file contains no valid data rows")

        logger.info(
            f"Successfully parsed {len(records)} records from CSV"
            + (f" ({len(errors)} rows had errors)" if errors else "")
        )

        return records

    @staticmethod
    def _parse_csv(csv_content: str) -> Tuple[List[CostDataRecord], List[str], List[int]]:
        """Parse rows; returns (valid records, "Row N: reason" messages, file line of each record)."""
        errors: List[str] = []
        records: List[CostDataRecord] = []
        rows: List[int] = []

        try:
            # Parse CSV
            reader = csv.DictReader(io.StringIO(csv_content))

            # Validate header
            expected_headers = {"date", "provider", "gpu_type", "cost_usd"}
            if not reader.fieldnames:
                raise ValueError("CSV file is empty or has no header row")

            actual_headers = set(reader.fieldnames)
            if not expected_headers.issubset(actual_headers):
                missing = expected_headers - actual_headers
                raise ValueError(
                    f"CSV header is missing required columns: {', '.join(missing)}. "
                    f"Expected columns: {', '.join(sorted(expected_headers))}"
                )

            currency_header = next((h for h in reader.fieldnames if h and h.strip().lower() == "currency"), None)

            # Parse and validate each row
            for row in reader:
                row_num = reader.line_num  # file line, so blank or multi-line rows do not shift numbers
                try:
                    # Extract and validate team_id (optional)
                    team_id = (row.get("team_id") or "").strip() or None

                    # Extract and validate date
                    date_str = (row.get("date") or "").strip()
                    if not date_str:
                        errors.append(f"Row {row_num}: Missing date field")
                        continue

                    try:
                        date_value = date_type.fromisoformat(date_str)
                    except ValueError:
                        errors.append(f"Row {row_num}: Invalid date format '{date_str}'. Expected YYYY-MM-DD")
                        continue

                    # Extract and validate provider
                    provider = (row.get("provider") or "").strip()
                    if not provider:
                        errors.append(f"Row {row_num}: Missing provider field")
                        continue

                    # Extract and validate gpu_type
                    gpu_type = (row.get("gpu_type") or "").strip()
                    if not gpu_type:
                        errors.append(f"Row {row_num}: Missing gpu_type field")
                        continue

                    currency = (row.get(currency_header) or "").strip() if currency_header else ""
                    if currency.upper() not in ("", "USD"):
                        errors.append(f"Row {row_num}: currency is {currency[:20]}. {REFUSED}")
                        continue

                    # Extract and validate cost_usd
                    cost_str = (row.get("cost_usd") or "").strip()
                    if not cost_str:
                        errors.append(f"Row {row_num}: Missing cost_usd field")
                        continue

                    try:
                        cost_value = Decimal(cost_str)
                        if cost_value <= 0:
                            errors.append(f"Row {row_num}: cost_usd must be positive, got {cost_str}")
                            continue
                        # Bounds are checked on the value that is stored (2 decimals)
                        if not cost_value.is_finite() or cost_value >= MAX_COST_USD - Decimal("0.005"):
                            errors.append(f"Row {row_num}: cost_usd is too large, got {cost_str}")
                            continue
                        if round(cost_value, 2) == 0:
                            errors.append(f"Row {row_num}: cost_usd rounds to 0.00, got {cost_str}")
                            continue
                    except (InvalidOperation, ValueError):
                        errors.append(f"Row {row_num}: Invalid cost_usd value '{cost_str}'. Expected decimal number")
                        continue

                    # Create and validate record using Pydantic
                    record = CostDataRecord(
                        team_id=team_id,
                        date=date_value,
                        provider=provider,
                        gpu_type=gpu_type,
                        cost_usd=cost_value,
                    )
                    records.append(record)
                    rows.append(row_num)

                except ValidationError as e:
                    # Pydantic validation errors
                    error_messages = "; ".join(f"{err['loc'][0]}: {err['msg']}" for err in e.errors())
                    errors.append(f"Row {row_num}: {error_messages}")
                    continue
                except Exception:
                    logger.exception("CSV row %s could not be read", row_num)
                    errors.append(f"Row {row_num}: Could not be read")
                    continue

            return records, errors, rows

        except csv.Error as e:
            raise ValueError(f"CSV parsing error: {str(e)}")
        except Exception as e:
            if isinstance(e, ValueError):
                raise
            raise ValueError(f"Error parsing CSV file: {str(e)}")

    def ingest_cost_data(self, file_path: Optional[Path] = None, team_id: Optional[str] = None) -> IngestionResult:
        """
        Ingest cost data from file into database.

        Process:
        1. Load and validate JSON data
        2. Normalize each record
        3. Upsert into database with idempotency
        4. Track inserted/updated/failed counts
        5. Commit transaction if successful

        Args:
            file_path: Path to JSON file. If None, uses default mock data.

        Returns:
            IngestionResult with operation statistics

        Raises:
            Exception: If critical error occurs during ingestion
        """
        result = IngestionResult(
            total_records=0,
            inserted=0,
            updated=0,
            failed=0,
        )

        try:
            # Load and validate data
            cost_export = self.load_mock_data(file_path)
            result.total_records = len(cost_export.cost_data)

            logger.info(f"Starting ingestion of {result.total_records} cost records")

            # Process each record
            for idx, record in enumerate(cost_export.cost_data, 1):
                try:
                    # Normalize data
                    normalized_data = self.normalize_record(record, default_team_id=team_id)

                    # Upsert to database
                    operation = self.upsert_cost_snapshot(normalized_data)

                    if operation == "inserted":
                        result.inserted += 1
                    else:
                        result.updated += 1

                    logger.debug(
                        f"Record {idx}/{result.total_records}: {operation} "
                        f"{normalized_data['date']} | {normalized_data['provider']} | "
                        f"{normalized_data['gpu_type']} | ${normalized_data['cost_usd']}"
                    )

                except Exception as e:
                    result.failed += 1
                    error_msg = f"Record {idx}: {_reason(e)}"
                    result.errors.append(error_msg)
                    logger.error(f"Failed to process record {idx}: {e}")
                    continue

            # Commit all changes if we got here without critical errors
            self.db.commit()

            logger.info(
                f"Ingestion complete: {result.inserted} inserted, " f"{result.updated} updated, {result.failed} failed"
            )

            return result

        except Exception as e:
            # Rollback on critical errors
            self.db.rollback()
            logger.error(f"Critical error during ingestion: {e}")
            raise

    def ingest_cost_data_from_csv(self, csv_content: str, team_id: Optional[str] = None) -> IngestionResult:
        """
        Ingest cost data from CSV content into database.

        Process:
        1. Parse and validate CSV content
        2. Normalize each record
        3. Upsert into database with idempotency
        4. Track inserted/updated/failed counts
        5. Commit transaction if successful

        Args:
            csv_content: CSV file content as string

        Returns:
            IngestionResult with operation statistics

        Raises:
            ValueError: If CSV format is invalid or data validation fails
            Exception: If critical error occurs during ingestion
        """
        result = IngestionResult(
            total_records=0,
            inserted=0,
            updated=0,
            failed=0,
        )

        try:
            # Parse and validate CSV
            records = self.parse_csv_file(csv_content)
            result.total_records = len(records)

            logger.info(f"Starting CSV ingestion of {result.total_records} cost records")

            # Process each record
            for idx, record in enumerate(records, 1):
                try:
                    # Normalize data
                    normalized_data = self.normalize_record(record, default_team_id=team_id)

                    # Upsert to database
                    operation = self.upsert_cost_snapshot(normalized_data)

                    if operation == "inserted":
                        result.inserted += 1
                    else:
                        result.updated += 1

                    logger.debug(
                        f"Record {idx}/{result.total_records}: {operation} "
                        f"{normalized_data['date']} | {normalized_data['provider']} | "
                        f"{normalized_data['gpu_type']} | ${normalized_data['cost_usd']}"
                    )

                except Exception as e:
                    result.failed += 1
                    error_msg = f"Record {idx}: {_reason(e)}"
                    result.errors.append(error_msg)
                    logger.error(f"Failed to process record {idx}: {e}")
                    continue

            # Commit all changes if we got here without critical errors
            self.db.commit()

            logger.info(
                f"CSV ingestion complete: {result.inserted} inserted, "
                f"{result.updated} updated, {result.failed} failed"
            )

            return result

        except ValueError as e:
            # CSV parsing/validation errors - don't commit
            self.db.rollback()
            logger.error(f"CSV validation error: {e}")
            # Re-raise as ValueError with clear message
            raise

    def ingest_csv_rows(
        self, rows: List[Tuple[int, CostDataRecord]], team_id: str
    ) -> Tuple[int, int, List[CsvRowError]]:
        """Store parsed CSV rows one savepoint each, so one refused row never loses the others.

        Returns (inserted, updated, rejected). Reasons are generic; details go to the log.
        """
        inserted = updated = 0
        rejected: List[CsvRowError] = []
        for row, record in rows:
            try:
                normalized = self.normalize_record(record, default_team_id=team_id)
            except ValueError as exc:
                rejected.append(CsvRowError(row=row, reason=str(exc)))
                continue
            try:
                with self.db.begin_nested():
                    operation = self.upsert_cost_snapshot(normalized)
            except Exception:
                logger.exception("CSV row %s could not be stored", row)
                rejected.append(CsvRowError(row=row, reason="Could not be stored"))
                continue
            if operation == "inserted":
                inserted += 1
            else:
                updated += 1
        self.db.commit()
        return inserted, updated, rejected

    def ingest_cost_records(self, *, records: List[CostDataRecord], team_id: Optional[str] = None) -> IngestionResult:
        """
        Ingest cost data from in-memory records (API ingestion).
        """
        result = IngestionResult(
            total_records=0,
            inserted=0,
            updated=0,
            failed=0,
        )
        result.total_records = len(records)

        for idx, record in enumerate(records, 1):
            try:
                normalized_data = self.normalize_record(record, default_team_id=team_id)
                operation = self.upsert_cost_snapshot(normalized_data)
                if operation == "inserted":
                    result.inserted += 1
                else:
                    result.updated += 1
            except Exception as e:
                result.failed += 1
                logger.error(f"Failed to process record {idx}: {e}")
                result.errors.append(f"Record {idx}: {_reason(e)}")
                continue

        if result.failed == 0:
            self.db.commit()
        else:
            # Commit successful rows; errors are tracked for response
            self.db.commit()

        return result
