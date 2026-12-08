"""Observability: OpenTelemetry tracing, Prometheus metrics, Sentry."""

import logging
import re
from typing import Any, Optional
from urllib.parse import parse_qsl

from app.core.config import get_settings

settings = get_settings()
logger = logging.getLogger(__name__)

# Headers and keys to scrub from Sentry events (never send to Sentry)
_SENTRY_SCRUB_HEADERS = frozenset(
    {
        "authorization",
        "x-api-key",
        "x-csrf-token",
        "cookie",
        "set-cookie",
        "proxy-authorization",
        "x-forwarded-authorization",
    }
)

# Keys to scrub from request data / context
_SENTRY_SCRUB_KEYS = frozenset(
    {
        "password",
        "secret",
        "token",
        "api_key",
        "apikey",
        "authorization",
        "cookie",
        "csrf",
        "credential",
        "webhook_url",
        "slack_webhook",
        "stripe_key",
        "encryption_key",
        "private_key",
    }
)

# OAuth callbacks (e.g. /api/v1/auth/google/callback) carry one-time credentials
# in the query string: code, state, and provider error details. Sentry copies a
# request's query string into each error event and transaction it builds, and
# its HTTP integrations put query strings into span and breadcrumb data. For
# callback paths the query is filtered on every one of those surfaces; the path,
# status, error type and trace ids are kept.
_FILTERED = "[Filtered]"
_OAUTH_CALLBACK_PATH = re.compile(r"/api/v1/auth/[A-Za-z0-9_-]+/callback/?(?=[?#\s\"'<>]|$)")
_OAUTH_CALLBACK_QUERY = re.compile(r"(/api/v1/auth/[A-Za-z0-9_-]+/callback/?)\?[^\s\"'<>#]*")
_QUERY_KEYS = frozenset({"query_string", "query", "http.query", "url.query"})


def _mentions_oauth_callback(value: Any) -> bool:
    return isinstance(value, str) and _OAUTH_CALLBACK_PATH.search(value) is not None


def _scrub_oauth_callbacks(value: Any, in_callback: bool = False) -> Any:
    """
    Filter OAuth callback query strings anywhere in a Sentry payload.

    Any text containing a callback URL loses its query. In a mapping that names a
    callback (a request, span or breadcrumb whose URL, route or transaction is a
    callback path), or anywhere inside an event about a callback, query fields are
    replaced outright, since they hold the query without the path.
    """
    if isinstance(value, str):
        return _OAUTH_CALLBACK_QUERY.sub(rf"\1?{_FILTERED}", value)
    if isinstance(value, dict):
        callback = in_callback or any(_mentions_oauth_callback(item) for item in value.values())
        return {
            key: (_FILTERED if callback and key in _QUERY_KEYS and item else _scrub_oauth_callbacks(item, callback))
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return type(value)(_scrub_oauth_callbacks(item, in_callback) for item in value)
    return value


def _event_is_oauth_callback(event: dict) -> bool:
    request = event.get("request")
    url = request.get("url") if isinstance(request, dict) else None
    return _mentions_oauth_callback(event.get("transaction")) or _mentions_oauth_callback(url)


# Stack frames carry local variables. In the OAuth modules those include the
# code, state, browser binding, Google tokens and the client secret, and in any
# frame of a callback request (httpx included) the same values can appear as
# arguments. Those frames keep their function, file and line but lose `vars`.
_OAUTH_MODULES = ("app.auth.oauth_google", "app.api.routes.auth_oauth")
# Values shorter than this are not searched for: too likely to match unrelated text
_MIN_SECRET_LENGTH = 8


def _strip_frame_vars(value: Any, every_frame: bool) -> None:
    if isinstance(value, dict):
        frames = value.get("frames")
        if isinstance(frames, list):
            for frame in frames:
                if isinstance(frame, dict) and (
                    every_frame or str(frame.get("module") or "").startswith(_OAUTH_MODULES)
                ):
                    frame.pop("vars", None)
        for item in value.values():
            _strip_frame_vars(item, every_frame)
    elif isinstance(value, list):
        for item in value:
            _strip_frame_vars(item, every_frame)


def _known_oauth_secrets(event: dict) -> set:
    """The callback's own query values and the Google client secret: removed wherever they appear."""
    values: set[str] = set()
    request = event.get("request")
    query = request.get("query_string") if isinstance(request, dict) else None
    if isinstance(query, str):
        values.update(value for _, value in parse_qsl(query, keep_blank_values=True))
    values.add(settings.GOOGLE_CLIENT_SECRET or "")
    return {value for value in values if len(value) >= _MIN_SECRET_LENGTH and value != _FILTERED}


def _replace_values(value: Any, secrets: set) -> Any:
    if isinstance(value, str):
        for secret in secrets:
            if secret in value:
                value = value.replace(secret, _FILTERED)
        return value
    if isinstance(value, dict):
        return {key: _replace_values(item, secrets) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return type(value)(_replace_values(item, secrets) for item in value)
    return value


def _sentry_redact_oauth_callback(event: Any, hint: Any) -> Any:
    """
    before_send_transaction / before_send_span / before_send_log, and the last step
    of before_send: OAuth callback queries, the values they carried, the Google
    client secret, and local variables of OAuth frames never leave the process.
    """
    if not isinstance(event, dict):
        return event
    callback = _event_is_oauth_callback(event)
    secrets = _known_oauth_secrets(event) if callback else _known_oauth_secrets({})
    event = _scrub_oauth_callbacks(event, callback)
    _strip_frame_vars(event, every_frame=callback)
    return _replace_values(event, secrets) if secrets else event


def _sentry_before_breadcrumb(crumb: Any, hint: Any) -> Any:
    """Breadcrumbs (HTTP client calls, log records) lose OAuth callback queries too."""
    if not isinstance(crumb, dict):
        return crumb
    return _scrub_oauth_callbacks(crumb)


def _sentry_before_send(event: dict, hint: dict) -> Optional[dict]:
    """
    Scrub sensitive data before sending to Sentry.
    Removes auth headers, API keys, cookies, webhook URLs, and similar.
    """
    # Scrub request headers
    request = event.get("request")
    if request and isinstance(request.get("headers"), dict):
        headers = request["headers"]
        for key in list(headers.keys()):
            if key.lower() in _SENTRY_SCRUB_HEADERS:
                headers[key] = "[Filtered]"

    # Scrub cookies
    if request and "cookies" in request:
        request["cookies"] = "[Filtered]"

    # Scrub env vars that might contain secrets
    contexts = event.get("contexts", {})
    runtime = contexts.get("runtime")
    if isinstance(runtime, dict):
        env = runtime.get("env", {})
        if isinstance(env, dict):
            for key in list(env.keys()):
                if any(s in str(key).lower() for s in _SENTRY_SCRUB_KEYS):
                    env[key] = "[Filtered]"

    # Scrub extra/context that might have sensitive data
    extra = event.get("extra", {})
    if isinstance(extra, dict):
        for key in list(extra.keys()):
            if any(s in str(key).lower() for s in _SENTRY_SCRUB_KEYS):
                extra[key] = "[Filtered]"

    # Scrub URLs that might contain secrets (webhook URLs, etc.)
    if request and isinstance(request.get("url"), str):
        url = request["url"]
        if "webhook" in url.lower() or "hooks.slack" in url.lower():
            request["url"] = "[Filtered]"

    return _sentry_redact_oauth_callback(event, hint)


def _sentry_privacy_options() -> dict:
    """
    Settings both Sentry clients (API and Celery) share, so neither sends credentials.

    - include_local_variables=False: stack frames keep their function, file and line
      but carry no local variables. Frame variables held plaintext passwords (the
      parsed request body, Pydantic models such as UserCreate, hashing arguments),
      and a model's repr can't be scrubbed by key. This is the primary protection.
    - EventScrubber(recursive=True): Sentry's default key denylist (password, secret,
      token, api_key, cookie, authorization, ...) applied at every depth of the
      request, extra, user, breadcrumb and span data, not only the top level.
    - send_default_pii=False and the before_send hooks are unchanged.
    """
    from sentry_sdk.scrubber import EventScrubber

    return {
        "send_default_pii": False,
        "include_local_variables": False,
        "event_scrubber": EventScrubber(recursive=True, send_default_pii=False),
        "before_send": _sentry_before_send,
        "before_send_transaction": _sentry_redact_oauth_callback,
        "before_send_span": _sentry_redact_oauth_callback,
        "before_send_log": _sentry_redact_oauth_callback,
        "before_breadcrumb": _sentry_before_breadcrumb,
    }


def _should_enable_sentry() -> bool:
    """Only enable Sentry when DSN is set and not in test environment."""
    if not settings.SENTRY_DSN:
        return False
    if settings.ENV == "test":
        return False
    return True


def init_sentry() -> None:
    """Initialize Sentry error monitoring for FastAPI/API process."""
    if not _should_enable_sentry():
        logger.debug("Sentry disabled (no SENTRY_DSN or ENV=test)")
        return
    try:
        import sentry_sdk
        from sentry_sdk.integrations.fastapi import FastApiIntegration
        from sentry_sdk.integrations.sqlalchemy import SqlalchemyIntegration

        sentry_sdk.init(
            dsn=settings.SENTRY_DSN,
            environment=settings.SENTRY_ENVIRONMENT or settings.ENV,
            release=settings.SENTRY_RELEASE or None,
            traces_sample_rate=0.1,
            profiles_sample_rate=0.1,
            max_request_body_size="never",  # Avoid sending request bodies (may contain secrets)
            **_sentry_privacy_options(),
            integrations=[
                FastApiIntegration(transaction_style="url"),
                SqlalchemyIntegration(),
            ],
        )
        logger.info("Sentry initialized (API)")
    except Exception as e:
        logger.warning(f"Sentry init failed: {e}")


def init_sentry_celery() -> None:
    """Initialize Sentry for Celery worker process. Call from worker_init signal."""
    if not _should_enable_sentry():
        logger.debug("Sentry disabled for Celery (no SENTRY_DSN or ENV=test)")
        return
    try:
        import sentry_sdk
        from sentry_sdk.integrations.celery import CeleryIntegration

        sentry_sdk.init(
            dsn=settings.SENTRY_DSN,
            environment=settings.SENTRY_ENVIRONMENT or settings.ENV,
            release=settings.SENTRY_RELEASE or None,
            traces_sample_rate=0.1,
            max_request_body_size="never",
            **_sentry_privacy_options(),
            integrations=[
                CeleryIntegration(monitor_beat_tasks=False),
            ],
        )
        logger.info("Sentry initialized (Celery)")
    except Exception as e:
        logger.warning(f"Sentry Celery init failed: {e}")


def init_opentelemetry() -> None:
    """Initialize OpenTelemetry tracing (uses OTEL_* env vars)."""
    if not settings.OTEL_ENABLED:
        logger.debug("OpenTelemetry disabled")
        return
    try:
        from opentelemetry import trace
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import (
            OTLPSpanExporter,
        )
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor

        provider = TracerProvider()
        endpoint = settings.OTEL_EXPORTER_OTLP_ENDPOINT.rstrip("/")
        if not endpoint.endswith("/v1/traces"):
            endpoint = f"{endpoint}/v1/traces" if "/v1/" not in endpoint else endpoint
        exporter = OTLPSpanExporter(endpoint=endpoint)
        provider.add_span_processor(BatchSpanProcessor(exporter))
        trace.set_tracer_provider(provider)
        logger.info("OpenTelemetry tracing initialized")
    except Exception as e:
        logger.warning(f"OpenTelemetry init failed: {e}")


def instrument_app(app):  # noqa: ANN001
    """Instrument FastAPI app with OpenTelemetry (call after app creation)."""
    if not settings.OTEL_ENABLED:
        return
    try:
        from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor

        FastAPIInstrumentor.instrument_app(app)
    except Exception as e:
        logger.warning(f"OpenTelemetry instrumentation failed: {e}")
