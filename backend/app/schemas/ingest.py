"""Schemas for ingestion endpoints."""

from datetime import datetime, date as date_type
from decimal import Decimal
from typing import List, Optional

from pydantic import BaseModel, Field, field_validator
from pydantic_core import PydanticCustomError


class UsageMetric(BaseModel):
    timestamp: datetime = Field(..., description="Sample timestamp")
    provider: str = Field(..., min_length=1, max_length=100)
    gpu_type: str = Field(..., min_length=1, max_length=100)
    gpu_hours: Decimal = Field(..., description="Busy GPU-hours for this interval (utilization x time)")
    allocated_gpu_hours: Decimal = Field(
        Decimal(0),
        description="GPU-hours the GPU was present and powered for this interval; used to measure idle waste",
    )
    tags: Optional[dict] = Field(default_factory=dict)

    # Checked here, not with Field(ge=0): a Decimal in the error context can't be serialized,
    # which turned a bad value into a 500 instead of a 422.
    @field_validator("gpu_hours", "allocated_gpu_hours")
    @classmethod
    def _not_negative(cls, v: Decimal) -> Decimal:
        if v < 0:
            raise PydanticCustomError("negative_value", "must not be negative")
        return v


class UsageIngestRequest(BaseModel):
    metrics: List[UsageMetric] = Field(..., min_length=1)


class CostMetric(BaseModel):
    date: date_type = Field(..., description="Date for cost snapshot")
    provider: str = Field(..., min_length=1, max_length=100)
    gpu_type: str = Field(..., min_length=1, max_length=100)
    cost_usd: Decimal = Field(...)

    @field_validator("cost_usd")
    @classmethod
    def _positive(cls, v: Decimal) -> Decimal:
        if v <= 0:
            raise PydanticCustomError("not_positive", "must be greater than zero")
        return v


class CostIngestRequest(BaseModel):
    records: List[CostMetric] = Field(..., min_length=1)
