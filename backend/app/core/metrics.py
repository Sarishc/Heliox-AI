"""Prometheus metrics for request latency, error rate, and throughput.

The API runs several processes, and a scrape reaches only one of them. With PROMETHEUS_MULTIPROC_DIR
set (the Docker image sets it), they share their numbers through files there, and /metrics adds them up.
"""

import logging
import os
from pathlib import Path
from typing import Any, Mapping

_MULTIPROC_DIR = os.environ.get("PROMETHEUS_MULTIPROC_DIR")
if _MULTIPROC_DIR:
    # prometheus_client reads the variable when it is imported, and needs the folder to exist
    try:
        os.makedirs(_MULTIPROC_DIR, exist_ok=True)
        if not os.access(_MULTIPROC_DIR, os.W_OK):
            raise PermissionError(f"can't write to {_MULTIPROC_DIR}")
        # After a container restarts, a process can get the number of an earlier one; its requests are gone
        Path(_MULTIPROC_DIR, f"gauge_livesum_{os.getpid()}.db").unlink(missing_ok=True)
    except OSError as error:
        logging.getLogger(__name__).warning("Metrics cover one process only: %s", error)
        del os.environ["PROMETHEUS_MULTIPROC_DIR"]
        _MULTIPROC_DIR = None

from prometheus_client import (  # noqa: E402
    CONTENT_TYPE_LATEST,
    CollectorRegistry,
    Counter,
    Gauge,
    Histogram,
    generate_latest,
    multiprocess,
)

# Paths excluded from metrics (health probes, metrics endpoint - avoid noise)
METRICS_EXCLUDED_PATHS = frozenset(
    {
        "/health",
        "/health/db",
        "/api/v1/health",
        "/liveness",
        "/readiness",
        "/ready",
        "/metrics",
        "/",
    }
)

# Request count by method, path, status
REQUEST_COUNT = Counter(
    "heliox_http_requests_total",
    "Total HTTP requests",
    ["method", "path_template", "status_class"],
)

# Request latency histogram (seconds)
REQUEST_LATENCY = Histogram(
    "heliox_http_request_duration_seconds",
    "HTTP request latency in seconds",
    ["method", "path_template"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0),
)

# Error count (5xx)
ERROR_COUNT = Counter(
    "heliox_http_errors_total",
    "Total 5xx errors",
    ["method", "path_template"],
)

# In-flight requests gauge
IN_FLIGHT_REQUESTS = Gauge(
    "heliox_http_requests_in_flight",
    "Number of HTTP requests currently being processed",
    ["method"],
    multiprocess_mode="livesum",
)


def get_status_class(status_code: int) -> str:
    """Return status class (2xx, 3xx, 4xx, 5xx)."""
    if status_code < 300:
        return "2xx"
    if status_code < 400:
        return "3xx"
    if status_code < 500:
        return "4xx"
    return "5xx"


NO_ROUTE = "(no route)"
_METHODS = frozenset({"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"})


def method_label(method: str) -> str:
    return method if method in _METHODS else "OTHER"


def path_label(scope: Mapping[str, Any]) -> str:
    """The address pattern of a handled request, such as /api/v1/teams/{team_id}.

    Never the address itself: each new label value stays in memory, and callers choose the address.
    A request that no route took, or that was refused before routing, counts under one name.
    """
    if scope.get("route") is None:
        return NO_ROUTE
    names = {str(value): name for name, value in scope.get("path_params", {}).items()}
    return "/".join(f"{{{names[part]}}}" if part in names else part for part in scope["path"].split("/"))


def should_record_metrics(path: str) -> bool:
    """Return True if path should be included in request metrics."""
    return path not in METRICS_EXCLUDED_PATHS


def _forget_ended_processes(folder: str) -> None:
    """Requests that a process never finished are not in flight any more."""
    for file in Path(folder).glob("gauge_live*_*.db"):
        pid = int(file.stem.rsplit("_", 1)[1])
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            multiprocess.mark_process_dead(pid, folder)
        except PermissionError:
            pass  # it runs, as someone else


def get_metrics() -> tuple[bytes, str]:
    """Return Prometheus metrics output, for all API processes."""
    if not _MULTIPROC_DIR:
        return generate_latest(), CONTENT_TYPE_LATEST
    _forget_ended_processes(_MULTIPROC_DIR)
    registry = CollectorRegistry()
    multiprocess.MultiProcessCollector(registry, path=_MULTIPROC_DIR)
    return generate_latest(registry), CONTENT_TYPE_LATEST
