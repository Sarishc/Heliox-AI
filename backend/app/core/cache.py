"""Redis cache utilities."""

import logging
import os
import ssl
from typing import Any, Dict, Optional
from urllib.parse import parse_qsl, urlparse

import redis
from fastapi import HTTPException, status

from app.core.config import get_settings

settings = get_settings()
logger = logging.getLogger(__name__)

_redis_client: Optional[redis.Redis] = None


class RedisTLSConfigError(ValueError):
    """The Redis TLS settings are unsafe or unusable. The message holds no secrets."""


def redis_tls_options(url: str) -> Optional[Dict[str, Any]]:
    """
    TLS options for a Redis URL, or None for plain redis://.

    rediss:// always verifies the server certificate and hostname, against the
    system trust store or the PEM bundle in REDIS_SSL_CA_CERTS. There is no
    unverified mode and no fallback: anything that would weaken or bypass this
    raises RedisTLSConfigError, and callers fail closed.

    redis-py lets query options in the URL override the options passed in code,
    so a REDIS_URL carrying ssl_* options (e.g. ?ssl_cert_reqs=none) is refused.
    """
    parsed = urlparse(url)
    if any(name.lower().startswith("ssl") for name, _ in parse_qsl(parsed.query, keep_blank_values=True)):
        raise RedisTLSConfigError("REDIS_URL must not carry ssl_* options; Redis TLS is configured by the application")

    ca_certs = (settings.REDIS_SSL_CA_CERTS or "").strip()
    if parsed.scheme != "rediss":
        if ca_certs:
            raise RedisTLSConfigError("REDIS_SSL_CA_CERTS is set but REDIS_URL does not use rediss://")
        return None

    options: Dict[str, Any] = {"ssl_cert_reqs": ssl.CERT_REQUIRED, "ssl_check_hostname": True}
    if ca_certs:
        if not (os.path.isfile(ca_certs) and os.access(ca_certs, os.R_OK)):
            raise RedisTLSConfigError("REDIS_SSL_CA_CERTS does not name a readable file")
        options["ssl_ca_certs"] = ca_certs
    return options


def redis_connection_options(url: str, timeout: float) -> Dict[str, Any]:
    """redis-py client options for `url`: string replies, timeouts, and TLS for rediss://."""
    options: Dict[str, Any] = {
        "decode_responses": True,
        "socket_connect_timeout": timeout,
        "socket_timeout": timeout,
    }
    options.update(redis_tls_options(url) or {})
    return options


def get_redis() -> Optional[redis.Redis]:
    """
    Get Redis client for optional caching uses (forecasting, assistant, etc.).

    Returns None if Redis is unreachable. Callers that use Redis only for
    caching (not security) can handle None gracefully.

    Security-critical callers (rate limiting, brute force, token blacklist)
    must use require_redis() instead.
    """
    global _redis_client

    if _redis_client is not None:
        return _redis_client

    try:
        _redis_client = redis.from_url(
            settings.REDIS_URL,
            **redis_connection_options(settings.REDIS_URL, timeout=2),
        )
        _redis_client.ping()
        logger.info("Redis connection established")
    except RedisTLSConfigError as e:
        logger.error("Redis TLS configuration rejected: %s", e, extra={"service": "redis"})
        _redis_client = None
    except Exception as e:
        logger.warning(
            "Redis connection failed: %s",
            type(e).__name__,
            extra={"error_type": type(e).__name__, "service": "redis"},
        )
        # Do NOT cache None here — allows reconnect attempts on subsequent calls
        _redis_client = None

    return _redis_client


def require_redis() -> redis.Redis:
    """
    Get Redis client for security-critical uses.

    Raises HTTP 503 if Redis is unavailable.

    Failing open on security controls (rate limiting, brute-force protection,
    token blacklisting) is a security risk — a Redis outage must not silently
    disable these controls.
    """
    client = get_redis()
    if client is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Cache service unavailable. Please try again shortly.",
        )
    return client
