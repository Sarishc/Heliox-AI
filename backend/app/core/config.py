"""Application configuration management using Pydantic Settings."""

import ipaddress
import logging
from functools import lru_cache
from typing import List, Optional
from urllib.parse import urlsplit

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

logger = logging.getLogger(__name__)

_LOCAL_HOSTNAMES = {"localhost", "localhost.localdomain", "ip6-localhost", "ip6-loopback"}


def _public_https_url_problem(url: str) -> Optional[str]:
    """Return why ``url`` is not a public HTTPS URL, or None if it is."""
    url = url or ""
    if url != url.strip():
        return "has surrounding whitespace"
    try:
        parts = urlsplit(url)
        host = parts.hostname
    except ValueError:
        return "not a valid URL"
    if parts.scheme != "https":
        return "scheme must be https"
    if not host:
        return "missing host"
    host = host.rstrip(".").lower()
    if host in _LOCAL_HOSTNAMES or host.endswith(".localhost"):
        return "points at localhost"
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return None
    if address.is_loopback or address.is_unspecified:
        return "points at a loopback or unspecified address"
    return None


class Settings(BaseSettings):
    """Application settings with environment variable support."""

    # Application
    APP_NAME: str = "Heliox-AI"
    ENV: str = Field(default="dev", description="Environment: dev, staging, production")
    LOG_LEVEL: str = Field(default="INFO", description="Logging level")
    PORT: int = Field(
        default=8000,
        description="Server port (default: 8000, Railway uses PORT env var)",
    )

    # Database
    DATABASE_URL: str = Field(
        default="postgresql+psycopg2://postgres:postgres@postgres:5432/heliox",
        description="PostgreSQL connection string",
    )

    # Redis — REQUIRED. Redis is a hard dependency for rate limiting, brute-force
    # protection, and token blacklisting. The app refuses to start without it.
    # Use your ElastiCache primary endpoint (TLS-enabled clusters: rediss://).
    REDIS_URL: str = Field(
        description=(
            "Redis connection URL. REQUIRED — the app will not start without this. "
            "ElastiCache example: rediss://your-cluster.abc123.cache.amazonaws.com:6379 "
            "Local dev: redis://localhost:6379/0"
        )
    )
    REDIS_SSL_CA_CERTS: str = Field(
        default="",
        description=(
            "Path to a PEM bundle of CA certificates for rediss:// connections, for providers "
            "whose server certificate is not signed by a CA in the system trust store. Empty = "
            "system trust store. Certificates and hostnames are always verified for rediss://."
        ),
    )

    # CORS
    CORS_ENABLED: bool = Field(default=True, description="Enable CORS")
    CORS_ORIGINS: List[str] = Field(
        default=[],
        description="Allowed CORS origins (comma-separated list or JSON array). Required in production.",
    )

    # API
    API_V1_PREFIX: str = "/api/v1"
    API_BASE_URL: str = Field(
        default="http://localhost:8000",
        description="Public base URL of the API, used for the SAML ACS URL and SP entity ID. Required in production.",
    )

    # Reports
    REPORT_STORAGE_PATH: str = Field(
        default="app/data/reports",
        description="Local filesystem path to store generated reports",
    )
    REPORT_SHARE_DEFAULT_TTL_DAYS: int = Field(
        default=7, ge=1, le=365, description="Default share link expiration in days"
    )
    REPORT_SHARE_MAX_TTL_DAYS: int = Field(
        default=90, ge=1, le=365, description="Maximum share link expiration in days"
    )
    REPORT_SHARE_BASE_URL: str = Field(
        default="",
        description="Base URL for share links (e.g., https://app.example.com). Empty uses FRONTEND_URL.",
    )

    # Multi-tenant mode
    MULTI_TENANT: bool = Field(
        default=True,
        description="Enable multi-tenant isolation (requires team-scoped API keys)",
    )
    SINGLE_TENANT_TEAM_ID: str = Field(
        default="",
        description="Team ID to lock all queries to when MULTI_TENANT is false",
    )

    # Security - REQUIRED: No defaults for production safety
    SECRET_KEY: str = Field(description="Secret key for JWT token encoding (REQUIRED - set via environment variable)")

    ADMIN_API_KEY: str = Field(
        default="",
        description="Deprecated: API key for admin endpoints. Prefer RBAC (is_platform_admin). Empty = use platform admin only.",
    )

    # Integrations — also used for OAuth token encryption at rest.
    # REQUIRED in production/staging; optional in dev (a temporary key is generated).
    # Generate: python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())'
    LEDGER_SHADOW_WORKER_ENABLED: bool = Field(
        default=False,
        description=(
            "Registers and allows the shadow cost-ledger worker. Off by default. Never enables live billing: "
            "a team must also be in ledger mode 'shadow' and ENV must not be production."
        ),
    )
    INTEGRATIONS_ENCRYPTION_KEY: str = Field(
        default="",
        description=(
            "Fernet encryption key for integration configs and OAuth tokens at rest. "
            "REQUIRED in production/staging. "
            "Generate: python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())'"
        ),
    )

    @field_validator("INTEGRATIONS_ENCRYPTION_KEY")
    @classmethod
    def validate_encryption_key(cls, v: str) -> str:
        """Validate that the key is a well-formed Fernet key when provided."""
        if not v:
            return v  # Presence enforcement is handled in model_post_init
        try:
            from cryptography.fernet import Fernet

            Fernet(v.encode())
        except Exception:
            raise ValueError(
                "INTEGRATIONS_ENCRYPTION_KEY is not a valid Fernet key. "
                "It must be a URL-safe base64-encoded 32-byte key. "
                "Generate one with: python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())'"
            )
        return v

    # Usage Metering
    USAGE_METERING_SAMPLE_RATE: float = Field(
        default=1.0,
        description="Sampling rate for API usage metering (1.0 = 100%, 0.1 = 10%)",
    )

    # Rate Limiting (OWASP)
    RATE_LIMIT_WINDOW_SECONDS: int = Field(default=60, description="Time window for rate limiting (seconds)")
    RATE_LIMIT_MAX_REQUESTS: int = Field(
        default=600,
        description="Max requests per window per user/IP (500 req/min target for 100 users)",
    )
    RATE_LIMIT_LOGIN_ATTEMPTS: int = Field(
        default=5, description="Max login attempts per minute for one account from one client (OWASP: 5/min)"
    )
    LOGIN_LOCKOUT_AFTER: int = Field(default=5, description="Account lockout after N failed attempts")
    LOGIN_LOCKOUT_MINUTES: int = Field(default=15, description="Lockout duration in minutes")
    TRUSTED_PROXY_IPS: str = Field(
        default="",
        description=(
            "Comma-separated IPs/CIDRs of reverse proxies allowed to set X-Forwarded-For "
            "(e.g. the Next.js server or load balancer). Empty = trust no forwarding headers."
        ),
    )

    # Stripe Billing
    STRIPE_SECRET_KEY: str = Field(default="", description="Stripe secret key for payment processing")
    STRIPE_WEBHOOK_SECRET: str = Field(default="", description="Stripe webhook secret for signature verification")
    STRIPE_PRICE_ID_STARTER: str = Field(default="", description="Stripe price ID for Starter plan")
    STRIPE_PRICE_ID_GROWTH: str = Field(default="", description="Stripe price ID for Growth plan")
    STRIPE_PRICE_ID_ENTERPRISE: str = Field(default="", description="Stripe price ID for Enterprise plan")
    # Stripe Billing Meters (for usage-based billing)
    STRIPE_METER_API_REQUESTS: str = Field(
        default="",
        description="Stripe meter event name for API requests. Empty = skip export.",
    )
    STRIPE_METER_INGESTION: str = Field(
        default="",
        description="Stripe meter event name for ingestion line items. Empty = skip export.",
    )
    STRIPE_METER_GPU_NODES: str = Field(
        default="",
        description="Stripe meter event name for GPU nodes. Empty = skip export.",
    )
    STRIPE_METER_SEATS: str = Field(
        default="",
        description="Stripe meter event name for seats. Empty = skip export.",
    )

    # Google OAuth
    GOOGLE_CLIENT_ID: str = Field(default="", description="Google OAuth client ID")
    GOOGLE_CLIENT_SECRET: str = Field(default="", description="Google OAuth client secret")
    GOOGLE_REDIRECT_URI: str = Field(
        default="http://localhost:8000/api/v1/auth/google/callback",
        description="Google OAuth redirect URI",
    )
    FRONTEND_URL: str = Field(default="http://localhost:3000", description="Frontend URL for OAuth redirects")

    # CSRF: off unless CSRF_PROTECTION_ENABLED=true, in every environment (production warns when it is off)
    CSRF_PROTECTION_ENABLED: bool = Field(
        default=False,
        description="Enable CSRF validation for cookie-authenticated requests.",
    )

    # hCaptcha (CAPTCHA verification)
    HCAPTCHA_SECRET_KEY: str = Field(
        default="",
        description="hCaptcha secret key for server-side verification. Required when CAPTCHA is enforced. For local dev with test keys use 0x0000000000000000000000000000000000000000",
    )
    HCAPTCHA_SITE_KEY: str = Field(
        default="",
        description="hCaptcha site key (public) for frontend widget. Expose via NEXT_PUBLIC_HCAPTCHA_SITE_KEY.",
    )

    # Auth cookie settings
    AUTH_COOKIE_NAME: str = Field(default="heliox_session", description="Name of the httpOnly auth cookie")
    AUTH_COOKIE_SECURE: bool = Field(default=False, description="Set Secure flag (True in production over HTTPS)")

    # Observability
    SENTRY_DSN: str = Field(default="", description="Sentry DSN for error monitoring. Empty = disabled.")
    SENTRY_ENVIRONMENT: str = Field(default="", description="Sentry environment (defaults to ENV if empty)")
    SENTRY_RELEASE: str = Field(
        default="",
        description="Release version for Sentry (e.g. git SHA, semver). Empty = auto-detect.",
    )
    OTEL_ENABLED: bool = Field(default=False, description="Enable OpenTelemetry tracing")
    OTEL_EXPORTER_OTLP_ENDPOINT: str = Field(
        default="http://localhost:4317",
        description="OTLP exporter endpoint (Jaeger, etc.)",
    )
    LOG_JSON_FORMAT: bool = Field(default=True, description="Use JSON format for logs (structured logging)")

    # Feature flags (JSON or comma-separated key=value)
    FEATURE_FLAGS: str = Field(
        default="",
        description="Feature flags JSON or key=value pairs. Empty = all enabled.",
    )

    # Slack Notifications
    SLACK_WEBHOOK_URL: str = Field(default="", description="Slack Incoming Webhook URL for alerts")
    SLACK_WEBHOOK_ALLOWED_HOSTS: str = Field(
        default="hooks.slack.com",
        description="Comma-separated hosts that team webhook URLs may point at (https only); see webhook_url_policy",
    )
    SLACK_WEBHOOK_ALLOW_LOOPBACK: bool = Field(
        default=False,
        description="Local development only: also allow http(s)://localhost webhooks (needs ENV=dev as well)",
    )

    # Email: Resend, or any mailbox or mail service over SMTP
    RESEND_API_KEY: str = Field(
        default="",
        description="Resend API key for transactional email alerts. Empty = SMTP_HOST is used, if set.",
    )
    SMTP_HOST: str = Field(
        default="", description="Mail server, e.g. smtp.gmail.com. Used when RESEND_API_KEY is empty."
    )
    SMTP_PORT: int = Field(default=587, description="587 (STARTTLS) or 465 (TLS). Unencrypted sending isn't supported.")
    SMTP_USERNAME: str = Field(default="", description="Often the mailbox's address")
    SMTP_PASSWORD: str = Field(default="", description="For Gmail, an app password, not the account's password")
    EMAIL_FROM: str = Field(
        default="Heliox Alerts <alerts@heliox.ai>",
        description="From address for alert emails (a verified domain in Resend, or the SMTP mailbox)",
    )
    SUPPORT_EMAIL: str = Field(
        default="",
        description='Inbox that receives "Report a problem" messages. Empty = the button is hidden.',
    )
    EMAIL_DEV_OUTBOX_DIR: str = Field(
        default="",
        description=(
            "Development only: when set and RESEND_API_KEY is empty, emails are written to this "
            "folder (one .json and one .html file each) instead of being sent. Refused in production/staging."
        ),
    )

    # Scheduling
    DAILY_SUMMARY_HOUR: int = Field(
        default=9,
        ge=0,
        le=23,
        description="Hour (0-23) to send daily summary (default: 9 AM)",
    )
    TIMEZONE: str = Field(
        default="UTC",
        description="Timezone for scheduled tasks (e.g., 'America/New_York', 'UTC')",
    )

    # Demo environment
    DEMO_MODE: bool = Field(
        default=False,
        description=(
            "Enable hosted demo environment. When true: seed endpoint is always accessible, "
            "write operations on the demo tenant return 403, and GET /api/v1/demo/status is public."
        ),
    )
    DEMO_TENANT_ID: str = Field(
        default="",
        description=(
            "UUID of the demo tenant (Acme ML Platform team). Set after running the seed endpoint. "
            "Used by demo guard to block writes on the demo tenant."
        ),
    )
    DEMO_SIGNUP_URL: str = Field(
        default="https://app.heliox.ai/signup",
        description="Signup URL shown in demo 403 responses and the demo banner.",
    )

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", case_sensitive=True, extra="ignore")

    @field_validator("SECRET_KEY")
    @classmethod
    def validate_secret_key(cls, v: str) -> str:
        """Reject known-insecure secret values."""
        if not v or len(v) < 32:
            raise ValueError("SECRET_KEY must be at least 32 characters. " "Generate with: openssl rand -hex 32")
        insecure = (
            "dev-secret-key-change-me",
            "change-me",
            "secret-key-change-me",
            "ci-secret-key-for-testing-only",
            "heliox-admin-key-change",
            "admin-key-change",
        )
        v_lower = v.lower()
        for pattern in insecure:
            if pattern in v_lower:
                raise ValueError(
                    f"SECRET_KEY contains insecure pattern '{pattern}'. " "Generate a secure key: openssl rand -hex 32"
                )
        return v

    @field_validator("LOG_LEVEL")
    @classmethod
    def validate_log_level(cls, v: str) -> str:
        """Validate log level is one of the standard levels."""
        valid_levels = ["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]
        v_upper = v.upper()
        if v_upper not in valid_levels:
            raise ValueError(f"LOG_LEVEL must be one of {valid_levels}")
        return v_upper

    @field_validator("ENV")
    @classmethod
    def validate_env(cls, v: str) -> str:
        """Validate environment is one of the expected values."""
        valid_envs = ["dev", "staging", "production"]
        v_lower = v.lower()
        if v_lower not in valid_envs:
            raise ValueError(f"ENV must be one of {valid_envs}")
        return v_lower

    def model_post_init(self, __context) -> None:
        """Validate production-required settings after initialization."""
        # Security: In production, reject unsafe default URLs
        if self.ENV == "production":
            if "postgres:postgres" in self.DATABASE_URL:
                raise ValueError(
                    "DATABASE_URL must not use default postgres:postgres credentials in production. "
                    "Set a strong password via POSTGRES_PASSWORD."
                )
            if self.REDIS_URL == "redis://localhost:6379/0":
                raise ValueError("REDIS_URL must be explicitly set in production. " "Cannot use localhost default.")

        # Security: In production, secrets and CORS must be explicitly configured
        if self.ENV == "production":
            # Validate CORS_ORIGINS is set and doesn't include localhost
            if not self.CORS_ORIGINS:
                raise ValueError(
                    "CORS_ORIGINS must be explicitly set via environment variable in production. " "Cannot be empty."
                )
            localhost_origins = [origin for origin in self.CORS_ORIGINS if "localhost" in origin.lower()]
            if localhost_origins:
                raise ValueError(
                    f"CORS_ORIGINS cannot include localhost origins in production: {localhost_origins}. "
                    "Use production domain names only."
                )

            # FRONTEND_URL builds reset/verification/invite links and SSO redirects; its
            # default points at localhost, so production must set a public HTTPS URL.
            frontend_problem = _public_https_url_problem(self.FRONTEND_URL)
            if frontend_problem:
                raise ValueError(
                    f"FRONTEND_URL must be the public HTTPS URL of the web app in production "
                    f"({frontend_problem}). Set FRONTEND_URL, e.g. https://app.example.com."
                )

            # API_BASE_URL builds the SAML ACS URL and SP entity ID that identity
            # providers post to; its default also points at localhost.
            api_base_problem = _public_https_url_problem(self.API_BASE_URL)
            if api_base_problem:
                raise ValueError(
                    f"API_BASE_URL must be the public HTTPS URL people reach /api on (the web app's) in production "
                    f"({api_base_problem}). Set API_BASE_URL, e.g. https://app.example.com."
                )

            # GOOGLE_REDIRECT_URI is the callback Google sends users back to; its default is
            # localhost. It must be on the web app's host: the sign-in cookies are set there, and the
            # app passes /api on to the API. Only enforced when Google sign-in is configured (it is optional).
            if self.GOOGLE_CLIENT_ID and self.GOOGLE_CLIENT_SECRET:
                google_problem = _public_https_url_problem(self.GOOGLE_REDIRECT_URI)
                if google_problem:
                    raise ValueError(
                        f"GOOGLE_REDIRECT_URI must be a public HTTPS URL in production when Google "
                        f"sign-in is enabled ({google_problem}). Set GOOGLE_REDIRECT_URI, e.g. "
                        f"https://app.example.com/api/v1/auth/google/callback."
                    )

        # Encryption key: required in production/staging; warn loudly in dev
        if self.ENV in ("production", "staging"):
            if not self.INTEGRATIONS_ENCRYPTION_KEY:
                raise ValueError(
                    "INTEGRATIONS_ENCRYPTION_KEY must be set in production/staging. "
                    "Generate: python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())'"
                )
        elif not self.INTEGRATIONS_ENCRYPTION_KEY:
            logger.warning(
                "INTEGRATIONS_ENCRYPTION_KEY is not set. A temporary key will be generated "
                "for this process — encrypted tokens will be unreadable after restart. "
                "Set INTEGRATIONS_ENCRYPTION_KEY in your .env for persistent encryption."
            )

        # The dev mail outbox writes reset and verification links to disk: only when ENV is dev
        # (an allow-list: any other environment refuses it).
        if self.EMAIL_DEV_OUTBOX_DIR and not is_development_env(self.ENV):
            raise ValueError(
                f"EMAIL_DEV_OUTBOX_DIR is for local development only (ENV one of {sorted(DEVELOPMENT_ENVS)}); "
                f"unset it for ENV={self.ENV!r}."
            )

        if "ENV" not in self.model_fields_set:
            logger.warning(
                "ENV is not set, so this process runs in development mode and the production checks are off. "
                "Set ENV=production for a deployment, or ENV=dev to run locally without this warning."
            )
        elif self.ENV == "production" and not self.CSRF_PROTECTION_ENABLED:
            logger.warning(
                "CSRF_PROTECTION_ENABLED is off in production. Set CSRF_PROTECTION_ENABLED=true to check the "
                "CSRF token on requests that use the session cookie."
            )

        # Tenant safety: if multi-tenant is disabled, require a single team ID
        if not self.MULTI_TENANT:
            if not self.SINGLE_TENANT_TEAM_ID:
                raise ValueError("SINGLE_TENANT_TEAM_ID must be set when MULTI_TENANT is false.")


# validate_env lower-cases ENV and allows only dev, staging and production.
DEVELOPMENT_ENVS = frozenset({"dev"})


def is_development_env(env: str) -> bool:
    return (env or "").strip().lower() in DEVELOPMENT_ENVS


@lru_cache
def get_settings() -> Settings:
    """
    Get cached settings instance.

    Using lru_cache ensures we only read environment variables once
    and reuse the same Settings instance throughout the application.
    """
    return Settings()
