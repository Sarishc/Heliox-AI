"""Schemas for /me endpoint."""

from pydantic import BaseModel, Field


class MeResponse(BaseModel):
    team_id: str
    role: str
    email: str | None = None
    must_confirm_email: bool = Field(False, description="Invites, API keys and cloud accounts wait for this")
    feature_flags: dict = Field(default_factory=dict)
