"""Schemas for ingestion endpoints."""

from datetime import datetime, date as date_type
from decimal import Decimal
from typing import List, Optional

from pydantic import BaseModel, Field

from app.core.currency import UsdOnly


class UsageMetric(BaseModel):
    timestamp: datetime = Field(..., description="Sample timestamp")
    provider: str = Field(..., min_length=1, max_length=100)
    gpu_type: str = Field(..., min_length=1, max_length=100)
    gpu_hours: Decimal = Field(..., ge=0, description="Busy GPU-hours for this interval (utilization x time)")
    allocated_gpu_hours: Decimal = Field(
        Decimal(0),
        ge=0,
        description="GPU-hours the GPU was present and powered for this interval; used to measure idle waste",
    )
    tags: Optional[dict] = Field(default_factory=dict)


class UsageIngestRequest(BaseModel):
    metrics: List[UsageMetric] = Field(..., min_length=1)


class CostMetric(BaseModel):
    date: date_type = Field(..., description="Date for cost snapshot")
    provider: str = Field(..., min_length=1, max_length=100)
    gpu_type: str = Field(..., min_length=1, max_length=100)
    cost_usd: Decimal = Field(..., gt=0)
    currency: UsdOnly = Field("USD", description="Only USD is accepted: amounts are not converted")


class CostIngestRequest(BaseModel):
    records: List[CostMetric] = Field(..., min_length=1)
