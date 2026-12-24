"""Schemas for team API keys."""

from datetime import datetime, timezone
from typing import Annotated, Literal, Optional
from uuid import UUID

from pydantic import AfterValidator, BaseModel, Field

# Stored without a zone; without one in the answer a browser would read it as local time
UtcDatetime = Annotated[datetime, AfterValidator(lambda v: v.replace(tzinfo=timezone.utc) if v.tzinfo is None else v)]


class TeamAPIKeyCreate(BaseModel):
    """Schema for creating a team API key."""

    key_name: str = Field(
        ...,
        min_length=1,
        max_length=255,
        description="Human-readable name for this API key",
    )
    team_id: UUID = Field(..., description="Team ID that will own this API key")
    scope: Literal["full", "ingest"] = Field(
        "full",
        description="full = all endpoints; ingest = POST /ingest/* only (available on the free plan)",
    )
    expires_in_days: Optional[int] = Field(
        None, ge=1, le=3650, description="Days until the key stops working; empty means it never does"
    )


class TeamAPIKeyResponse(BaseModel):
    """Schema for team API key response (without sensitive data)."""

    id: UUID
    team_id: UUID
    key_name: str
    is_active: bool
    scope: str = "full"
    last_used_at: Optional[UtcDatetime] = None
    expires_at: Optional[UtcDatetime] = None
    created_by: Optional[str] = Field(None, description="Email of whoever created or last rotated the key")
    creator_left: bool = Field(False, description="That person left the team or was disabled, but may know the key")
    created_at: datetime
    updated_at: datetime

    class Config:
        from_attributes = True


class TeamAPIKeyCreateResponse(BaseModel):
    """Schema for API key creation response (includes the key once)."""

    id: UUID
    team_id: UUID
    key_name: str
    api_key: str = Field(..., description="The API key value (only shown once on creation)")
    is_active: bool
    scope: str = "full"
    expires_at: Optional[UtcDatetime] = None
    created_at: datetime

    class Config:
        from_attributes = True
