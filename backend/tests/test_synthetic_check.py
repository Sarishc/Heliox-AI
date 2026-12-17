"""scripts/synthetic_check.py against a small server that plays the web app and the API."""

import json
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[2] / "scripts" / "synthetic_check.py"
OK = {"status": "ok"}
HEALTHY = {"checks": {"database": OK, "redis": OK, "celery": OK}}


@pytest.fixture
def site():
    """Yields (address, answers by path, requests seen)."""
    answers = {
        "/login": (200, "<title>Sign in | Heliox</title>"),
        "/api/v1/health": (200, json.dumps(HEALTHY)),
        "/api/v1/budgets": (200, "[]"),
    }
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append((self.path, self.headers.get("X-API-Key")))
            status, body = answers.get(self.path, (404, ""))
            self.send_response(status)
            if status == 302:
                self.send_header("Location", body)
            self.end_headers()
            self.wfile.write(body.encode())

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}", answers, seen
    server.shutdown()
    server.server_close()


def _run(address: str, key: str = "") -> subprocess.CompletedProcess:
    command = [sys.executable, str(SCRIPT), "--web", address + "/", "--api", address]
    return subprocess.run(
        command,
        env={**os.environ, "HELIOX_API_KEY": key},
        capture_output=True,
        text=True,
    )


def test_a_working_site_passes_and_only_the_api_read_gets_the_key(site):
    address, _, seen = site
    result = _run(address, "test-key")
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.count(": ok") == 3
    assert seen == [
        ("/login", None),
        ("/api/v1/health", None),
        ("/api/v1/budgets", "test-key"),
    ]


def test_without_a_key_it_says_what_it_skipped(site):
    result = _run(site[0])
    assert result.returncode == 0
    assert "skipped" in result.stdout


@pytest.mark.parametrize(
    "path, answer, said",
    [
        ("/login", (502, "Bad gateway"), "sign-in page: FAILED: answered 502"),
        (
            "/login",
            (200, "Parked domain"),
            "sign-in page: FAILED: this isn't the Heliox sign-in page",
        ),
        (
            "/api/v1/health",
            (
                200,
                json.dumps({"checks": {**HEALTHY["checks"], "celery": {"status": "degraded"}}}),
            ),
            "services: FAILED: answered 200, not working: celery",
        ),
        ("/api/v1/health", (502, "<html>"), "services: FAILED"),
        ("/api/v1/budgets", (401, "{}"), "read with an API key: FAILED: answered 401"),
        (
            "/api/v1/budgets",
            (302, "/elsewhere"),
            "read with an API key: FAILED: answered 302",
        ),
    ],
)
def test_each_failure_is_named_and_fails_the_run(site, path, answer, said):
    address, answers, seen = site
    answers[path] = answer
    result = _run(address, "test-key")
    assert result.returncode == 1
    assert said in result.stdout
    assert "Traceback" not in result.stderr
    assert len(seen) == 3  # the other checks still run, and no redirect is followed


def test_a_site_that_does_not_answer_fails():
    result = _run("http://127.0.0.1:9")
    assert result.returncode == 1
    assert "Traceback" not in result.stderr
