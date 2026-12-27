"""Heliox-AI database models."""

from app.models.api_usage import ApiUsage
from app.models.audit_log import AuditLog
from app.models.alert_settings import AlertSettings
from app.models.billing import TeamSubscription, TeamEntitlement
from app.models.budget import BudgetPolicy, BudgetEvent
from app.models.base import Base, TimestampMixin, UUIDMixin
from app.models.cost import CostSnapshot, UsageSnapshot
from app.models.auto_stop import AutoStopSettings, GpuNode, GpuWorkload, StopRequest
from app.models.gpu_reservation import GpuReservation, ReservationDay
from app.models.customer_margin import CustomerRevenue, ModelPrice
from app.models.business_metric import BusinessMetric
from app.models.experiment import Experiment, ExperimentAssignment, ExperimentResult
from app.models.job import Job
from app.models.oauth_identity import OAuthIdentity
from app.models.reporting import SavedReport, ReportShareLink, ReportRun
from app.models.team import Team
from app.models.team_api_key import TeamAPIKey
from app.models.team_saml_config import TeamSamlConfig
from app.models.team_invite import TeamInvite
from app.models.team_member import TeamMember
from app.models.recommendation_action import RecommendationAction
from app.models.stripe_meter_export import StripeMeterExport
from app.models.team_rollup import TeamDailyRollup
from app.models.inference import InferenceSpan, ModelCostSummary
from app.models.usage import UsageEvent, UsageDailyRollup
from app.models.user import User
from app.models.waitlist import WaitlistEntry
from app.models.invoice_total import InvoiceTotal
from app.models.ingest_rejection import IngestRejection
from app.models.team_activation import TeamActivation
from app.integrations.models import IntegrationConnection, IntegrationSyncRun
from app.models.cost_ledger import (
    BillingCanonicalFact,
    BillingUsageLedger,
    CostReconciliationAttempt,
    CostReconciliationBatch,
    CostReconciliationEntry,
    CostSourceAuthority,
    CostSourceAuthorityHistory,
    CostSourceConflict,
    CostSourceCoverage,
    CostSourceObservation,
    CostSourceRecord,
    CostSourceStream,
    CostSourceStreamBinding,
    CostSourceStreamCheckpoint,
    CostSourceStreamDay,
    CostSyncLease,
    CostSyncRunStream,
    CostSyncStaging,
    ManualCostRequest,
    TeamCostLedgerSettings,
)

# Export all models for easy importing
__all__ = [
    "GpuReservation",
    "ReservationDay",
    "Base",
    "TimestampMixin",
    "UUIDMixin",
    "Team",
    "TeamAPIKey",
    "TeamSamlConfig",
    "TeamInvite",
    "TeamMember",
    "Job",
    "CostSnapshot",
    "UsageSnapshot",
    "BusinessMetric",
    "Experiment",
    "ExperimentAssignment",
    "ExperimentResult",
    "AuditLog",
    "AlertSettings",
    "BudgetPolicy",
    "BudgetEvent",
    "ApiUsage",
    "TeamDailyRollup",
    "User",
    "WaitlistEntry",
    "InvoiceTotal",
    "IngestRejection",
    "TeamActivation",
    "SavedReport",
    "ReportShareLink",
    "ReportRun",
    "RecommendationAction",
    "StripeMeterExport",
    "TeamSubscription",
    "TeamEntitlement",
    "OAuthIdentity",
    "UsageEvent",
    "UsageDailyRollup",
    "IntegrationConnection",
    "IntegrationSyncRun",
    "InferenceSpan",
    "AutoStopSettings",
    "GpuNode",
    "GpuWorkload",
    "StopRequest",
    "CustomerRevenue",
    "ModelPrice",
    "ModelCostSummary",
    "BillingCanonicalFact",
    "BillingUsageLedger",
    "CostReconciliationAttempt",
    "CostReconciliationBatch",
    "CostReconciliationEntry",
    "CostSourceAuthority",
    "CostSourceAuthorityHistory",
    "CostSourceConflict",
    "CostSourceCoverage",
    "CostSourceObservation",
    "CostSourceRecord",
    "CostSourceStream",
    "CostSourceStreamBinding",
    "CostSourceStreamCheckpoint",
    "CostSourceStreamDay",
    "CostSyncLease",
    "CostSyncRunStream",
    "CostSyncStaging",
    "ManualCostRequest",
    "TeamCostLedgerSettings",
]

# Installs the filter that keeps deleted teams out of every query
from app.models import deleted_teams  # noqa: E402,F401
