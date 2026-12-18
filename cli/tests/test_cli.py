"""The CLI's own behaviour: settings, and how it reports trouble.

backend/tests/test_cli_and_sdk.py runs the commands against the real API.
"""

from __future__ import annotations

import httpx
import pytest
from typer.testing import CliRunner

from heliox_cli.main import app

runner = CliRunner()


@pytest.fixture(autouse=True)
def isolated_config(tmp_path, monkeypatch):
    """Redirect ~/.heliox to a temp dir so tests never touch the real config."""
    monkeypatch.setattr("heliox_cli.config._CONFIG_DIR", tmp_path / ".heliox")
    monkeypatch.setattr("heliox_cli.config._CONFIG_FILE", tmp_path / ".heliox" / "config.json")
    monkeypatch.setenv("HELIOX_API_KEY", "test-api-key-xxxx")
    monkeypatch.setenv("HELIOX_API_URL", "http://localhost:8000")


@pytest.fixture
def api(monkeypatch):
    """Let a function answer the CLI's requests."""
    real = httpx.Client

    def install(handler):
        monkeypatch.setattr(
            "heliox_cli.client.httpx.Client",
            lambda **kwargs: real(transport=httpx.MockTransport(handler), **kwargs),
        )

    return install


@pytest.mark.parametrize(
    "answer, said",
    [
        (httpx.Response(401, json={"message": "Invalid API key"}), "heliox auth login"),
        (
            httpx.Response(403, json={"error": "HTTPException", "message": "This feature requires the Growth plan"}),
            "requires the Growth plan",
        ),
        (
            httpx.Response(
                422,
                json={
                    "message": "Request validation failed",
                    "details": [{"loc": ["query", "days"], "msg": "must be at most 90"}],
                },
            ),
            "days: must be at most 90",
        ),
        (httpx.Response(502, text="<html>Bad gateway</html>"), "answered 502"),
    ],
)
def test_a_refused_request_says_why_and_fails(api, answer, said):
    api(lambda request: answer)
    result = runner.invoke(app, ["costs", "by-gpu"])
    assert result.exit_code == 1
    assert said in " ".join(result.output.split())


def test_no_connection_is_reported(api):
    def unreachable(request):
        raise httpx.ConnectError("refused")

    api(unreachable)
    result = runner.invoke(app, ["costs", "by-gpu"])
    assert result.exit_code == 1
    assert "Cannot connect" in result.output


def test_a_rate_limited_request_is_tried_again(api, monkeypatch):
    waits = []
    monkeypatch.setattr("heliox_cli.client.time.sleep", waits.append)
    answers = [httpx.Response(429, headers={"Retry-After": "3"}), httpx.Response(200, json=[])]
    api(lambda request: answers.pop(0))
    result = runner.invoke(app, ["budgets", "list"])
    assert result.exit_code == 0, result.output
    assert waits == [3]


def test_config_set_api_url_saves(monkeypatch):
    """config set api-url saves the value to the config file."""
    result = runner.invoke(app, ["config", "set", "api-url", "https://custom.api.com"])

    assert result.exit_code == 0, result.output
    assert "api-url" in result.output
    assert "custom.api.com" in result.output

    from heliox_cli.config import load_config
    cfg = load_config()
    assert cfg.api_url == "https://custom.api.com"


def test_config_list_shows_all_keys(monkeypatch):
    """config list shows api_url, email, team_id, default_output."""
    result = runner.invoke(app, ["config", "list"])

    assert result.exit_code == 0, result.output
    assert "api_url" in result.output
    assert "default_output" in result.output
    assert "team_id" in result.output


def test_version_flag_prints_version():
    """--version prints the version string and exits 0."""
    result = runner.invoke(app, ["--version"])
    assert result.exit_code == 0
    assert "heliox-cli" in result.output
    assert "0.1.0" in result.output
