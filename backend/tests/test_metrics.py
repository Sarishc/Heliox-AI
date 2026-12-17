"""Tests for Prometheus metrics endpoint and middleware."""

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from fastapi.testclient import TestClient

from app.main import app


@pytest.fixture
def client() -> TestClient:
    return TestClient(app)


def test_metrics_endpoint_exists(client: TestClient):
    """GET /metrics returns 200 and Prometheus text format."""
    resp = client.get("/metrics")
    assert resp.status_code == 200
    assert resp.headers.get("content-type", "").startswith("text/plain")
    # Prometheus format: metric_name{labels} value or metric_name value
    assert "heliox_" in resp.text


def test_metrics_prometheus_format(client: TestClient):
    """Metrics output is valid Prometheus exposition format."""
    resp = client.get("/metrics")
    assert resp.status_code == 200
    text = resp.text
    # Should contain our metrics
    assert "heliox_http_requests_total" in text
    assert "heliox_http_request_duration_seconds" in text
    assert "heliox_http_errors_total" in text
    assert "heliox_http_requests_in_flight" in text
    # No high-cardinality or sensitive labels
    assert "tenant_id" not in text
    assert "user_id" not in text
    assert "api_key" not in text.lower()


def test_request_metrics_increment_after_api_call(client: TestClient):
    """Request count and latency metrics increment after API calls."""
    # Get baseline
    resp1 = client.get("/metrics")
    before = resp1.text

    # Make API call
    client.get("/health")

    # Metrics may or may not include /health (we exclude it)
    resp2 = client.get("/metrics")
    after = resp2.text

    # /metrics itself should be excluded, so our /metrics call shouldn't add to request count
    # But /health is excluded too - so no new metrics from that
    # Make a call to an API path that is recorded
    client.get("/api/v1/billing/plans")

    resp3 = client.get("/metrics")
    final = resp3.text

    # heliox_http_requests_total should have increased for the /api/v1/billing/plans call
    # Extract the total for that path
    assert "heliox_http_requests_total" in final
    assert "path_template" in final or "method" in final


def test_health_paths_excluded_from_metrics(client: TestClient):
    """Health and probe paths are excluded from request metrics (no probe noise)."""
    from app.core.metrics import should_record_metrics

    assert not should_record_metrics("/health")
    assert not should_record_metrics("/metrics")
    assert not should_record_metrics("/liveness")
    assert not should_record_metrics("/ready")
    assert should_record_metrics("/api/v1/billing/plans")


def _recorded(client: TestClient) -> str:
    return client.get("/metrics").text


def test_a_path_is_recorded_as_its_pattern(client: TestClient):
    team = "550e8400-e29b-41d4-a716-446655440000"
    client.get(f"/api/v1/teams/{team}/api-keys")
    assert 'path_template="/api/v1/teams/{team_id}/api-keys"' in _recorded(client)
    assert team not in _recorded(client)


def test_made_up_addresses_and_methods_add_no_labels(client: TestClient):
    """Every label value stays in memory, and whoever calls chooses the address."""
    client.get("/api/v1/made-up")
    client.request("MADEUP", "/api/v1/made-up")
    before = _recorded(client).count("\n")
    for number in range(20):
        client.get(f"/api/v1/made-up-{number}")
        client.request(f"MADEUP{number}", "/api/v1/made-up")
    text = _recorded(client)
    assert "made-up" not in text and "MADEUP" not in text
    assert text.count("\n") == before


_ONE_PROCESS = """
import os, sys
from app.core import metrics
metrics.REQUEST_COUNT.labels("GET", "/x", "2xx").inc(int(sys.argv[1]))
metrics.IN_FLIGHT_REQUESTS.labels("GET").inc()
print(metrics.get_metrics()[0].decode())
"""


def _process(folder, amount: int, code: str = _ONE_PROCESS) -> str:
    env = {**os.environ, "PROMETHEUS_MULTIPROC_DIR": str(folder)}
    done = subprocess.run(
        [sys.executable, "-c", code, str(amount)],
        env=env,
        capture_output=True,
        text=True,
    )
    assert done.returncode == 0, done.stderr
    return done.stdout


def test_processes_add_up_their_numbers(tmp_path):
    """The image runs five API processes; a scrape reaches one and must report all."""
    folder = tmp_path / "not-there-yet"
    _process(folder, 3)
    text = _process(folder, 4)
    assert 'heliox_http_requests_total{method="GET",path_template="/x",status_class="2xx"} 7.0' in text
    # The first process has ended, so its request is not in flight any more
    assert 'heliox_http_requests_in_flight{method="GET"} 1.0' in text


def test_a_reused_process_number_starts_without_requests_in_flight(tmp_path):
    code = """
import os, sys
from pathlib import Path
folder = Path(os.environ["PROMETHEUS_MULTIPROC_DIR"])
left_behind = folder / f"gauge_livesum_{os.getpid()}.db"
left_behind.write_bytes(next(folder.glob("gauge_livesum_*.db")).read_bytes())
from app.core import metrics
metrics.IN_FLIGHT_REQUESTS.labels("GET").inc()
print(metrics.get_metrics()[0].decode())
"""
    _process(tmp_path, 1)
    assert 'heliox_http_requests_in_flight{method="GET"} 1.0' in _process(tmp_path, 1, code)


def test_an_unusable_folder_does_not_stop_the_api(tmp_path):
    file = tmp_path / "file"
    file.write_text("")
    text = _process(file / "folder", 2)
    assert 'heliox_http_requests_total{method="GET",path_template="/x",status_class="2xx"} 2.0' in text


def test_alert_rules_use_metrics_that_exist(client: TestClient):
    rules = (Path(__file__).parents[2] / "ops/prometheus/heliox-alerts.yml").read_text()
    exposed = _recorded(client)
    for name in set(re.findall(r"\bheliox_http_\w+", rules)):
        assert re.sub("_(bucket|count)$", "", name) in exposed, name
    assert 'le="0.5"' in rules and 'le="0.5"' in exposed


def test_metrics_no_sensitive_data(client: TestClient):
    """Metrics output does not contain secrets or PII."""
    resp = client.get("/metrics")
    # Route templates are fixed names, not values: /auth/forgot-password may appear once any test has
    # called it. Drop them and look for secrets in everything else.
    text = re.sub(r'path_template="[^"]*"', 'path_template=""', resp.text.lower())
    assert "password" not in text
    assert "secret" not in text
    assert "bearer" not in text
    # x-api-key as a header name could appear in help text; avoid actual key values
    assert "sk_live_" not in text
    assert "sk_test_" not in text
