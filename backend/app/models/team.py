"""Team model for Heliox-AI."""

from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING, List, Optional

from sqlalchemy import Boolean, DateTime, Index, Numeric, String, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TimestampMixin, UUIDMixin

if TYPE_CHECKING:
    from app.models.alert_settings import AlertSettings
    from app.models.team_saml_config import TeamSamlConfig
    from app.models.team_invite import TeamInvite
    from app.models.job import Job
    from app.models.team_api_key import TeamAPIKey
    from app.models.team_member import TeamMember
    from app.integrations.models import IntegrationConnection
    from app.models.usage import UsageEvent, UsageDailyRollup
    from app.models.billing import TeamSubscription, TeamEntitlement
    from app.models.oauth_identity import OAuthIdentity


class Team(Base, UUIDMixin, TimestampMixin):
    """
    Team model representing a team/organization in Heliox.

    A team can have multiple jobs and is used for organizing
    and tracking GPU usage and costs.
    """

    __tablename__ = "teams"
    __table_args__ = (
        # At most one demo and one load-test team (HLX-054)
        Index(
            "uq_teams_platform_role",
            "platform_role",
            unique=True,
            postgresql_where=text("platform_role IS NOT NULL"),
            sqlite_where=text("platform_role IS NOT NULL"),
        ),
        Index("ix_teams_deleted", "id", postgresql_where=text("deleted_at IS NOT NULL")),
    )

    # Fields
    name: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
        index=True,
        comment="Name of the team, unique among one owner's teams (HLX-054)",
    )
    monthly_budget_usd: Mapped[Optional[Decimal]] = mapped_column(
        Numeric(12, 2), nullable=True, comment="Monthly infra budget in USD"
    )

    # The platform's own teams (demo, load test) are found by this, never by name (HLX-054)
    platform_role: Mapped[Optional[str]] = mapped_column(
        String(20),
        nullable=True,
        comment="'demo' or 'load_test' for the platform's own teams; null for customers",
    )

    # HLX-076: set while the team looks at sample data; the first real row clears it and the sample
    sample_data_loaded_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        comment="When sample data was loaded; null when the team has none",
    )

    # HLX-108: a deleted team is out of reach (app.models.deleted_teams) and erased after 30 days
    deleted_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        comment="When the owner deleted the team; erased for good 30 days later",
    )

    # SSO Configuration
    allowed_email_domains: Mapped[Optional[List[str]]] = mapped_column(
        ARRAY(String(255)),
        nullable=True,
        comment="Allowed email domains for SSO (e.g., ['company.com'])",
    )
    sso_enabled: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        comment="Whether SSO is enabled for this team",
    )
    sso_enforce_domain: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        comment="Whether to enforce domain allowlist for SSO logins",
    )

    # Relationships
    # These load only when used: every page loads the team, which must not bring along all its jobs
    jobs: Mapped[List["Job"]] = relationship("Job", back_populates="team", cascade="all, delete-orphan", lazy="select")
    alert_settings: Mapped[Optional["AlertSettings"]] = relationship(
        "AlertSettings",
        back_populates="team",
        uselist=False,
        cascade="all, delete-orphan",
    )
    api_keys: Mapped[List["TeamAPIKey"]] = relationship(
        "TeamAPIKey",
        back_populates="team",
        cascade="all, delete-orphan",
        lazy="select",
    )
    members: Mapped[List["TeamMember"]] = relationship(
        "TeamMember",
        back_populates="team",
        cascade="all, delete-orphan",
        lazy="select",
    )
    integration_connections: Mapped[List["IntegrationConnection"]] = relationship(
        "IntegrationConnection",
        back_populates="team",
        cascade="all, delete-orphan",
        lazy="select",
    )
    usage_events: Mapped[List["UsageEvent"]] = relationship(
        "UsageEvent",
        back_populates="team",
        cascade="all, delete-orphan",
        lazy="select",  # Don't eager load usage events
    )
    usage_daily_rollups: Mapped[List["UsageDailyRollup"]] = relationship(
        "UsageDailyRollup",
        back_populates="team",
        cascade="all, delete-orphan",
        lazy="select",  # Don't eager load rollups
    )
    subscription: Mapped[Optional["TeamSubscription"]] = relationship(
        "TeamSubscription",
        back_populates="team",
        uselist=False,
        cascade="all, delete-orphan",
        lazy="select",
    )
    entitlement: Mapped[Optional["TeamEntitlement"]] = relationship(
        "TeamEntitlement",
        back_populates="team",
        uselist=False,
        cascade="all, delete-orphan",
        lazy="select",
    )
    oauth_identities: Mapped[List["OAuthIdentity"]] = relationship(
        "OAuthIdentity",
        back_populates="team",
        cascade="all, delete-orphan",
        lazy="select",
    )
    saml_config: Mapped[Optional["TeamSamlConfig"]] = relationship(
        "TeamSamlConfig",
        back_populates="team",
        uselist=False,
        cascade="all, delete-orphan",
        lazy="select",
    )
    invites: Mapped[List["TeamInvite"]] = relationship(
        "TeamInvite",
        back_populates="team",
        cascade="all, delete-orphan",
        lazy="select",
    )

    def __repr__(self) -> str:
        return f"<Team(id={self.id}, name={self.name})>"
