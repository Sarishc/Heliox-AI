"""HTTP client wrapping all Heliox API calls."""

from __future__ import annotations

import sys
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

import httpx


class APIError(Exception):
    """Raised for non-retryable API errors."""

    def __init__(self, message: str, status_code: int = 0):
        super().__init__(message)
        self.status_code = status_code


class HelioxClient:
    """Thin httpx wrapper for the Heliox REST API."""

    def __init__(self, api_url: str, api_key: Optional[str] = None, cookies: Optional[dict] = None):
        self._base = api_url.rstrip("/") + "/api/v1"
        headers: dict[str, str] = {"Accept": "application/json"}
        if api_key:
            headers["X-API-Key"] = api_key
        self._client = httpx.Client(headers=headers, cookies=cookies or {}, timeout=30.0)

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> "HelioxClient":
        return self

    def __exit__(self, *_: Any) -> None:
        self.close()

    # ── internal request helper ───────────────────────────────────────────────

    def _request(self, method: str, path: str, **kwargs: Any) -> Any:
        url = f"{self._base}{path}"
        try:
            resp = self._client.request(method, url, **kwargs)
        except httpx.ConnectError:
            base = self._base.replace("/api/v1", "")
            _error(
                f"Cannot connect to {base}. "
                "Check your connection or run `heliox config set api-url <url>`"
            )
        except httpx.TimeoutException:
            _error("Request timed out. The Heliox API may be slow — try again.")

        if resp.status_code == 429:
            retry_after = int(resp.headers.get("Retry-After", "5"))
            _warn(f"Rate limited. Waiting {retry_after}s…")
            time.sleep(retry_after)
            try:
                resp = self._client.request(method, url, **kwargs)
            except httpx.TransportError:
                _error("Connection failed on retry.")

        if resp.status_code == 401:
            _error("Not signed in, or the API key was revoked. Run `heliox auth login`.")
        if resp.status_code >= 400:
            _error(_message(resp))

        if resp.status_code == 204:
            return {}

        return resp.json()

    # ── Auth ──────────────────────────────────────────────────────────────────

    def login(self, email: str, password: str) -> None:
        """POST /auth/login. The session cookie stays on this client."""
        try:
            resp = self._client.post(
                f"{self._base}/auth/login", data={"username": email, "password": password}
            )
        except httpx.TransportError:
            _error(f"Cannot connect to {self._base.removesuffix('/api/v1')}.")
        if resp.status_code >= 400:
            raise APIError(_message(resp), resp.status_code)

    def create_api_key(self, team_id: str, name: str, earlier_id: str) -> dict:
        """A full-access key for this computer, in place of the one it made before, if still active."""
        path = f"{self._base}/teams/{team_id}/api-keys"
        # Set by the server, and required for changes made with a session cookie
        headers = {"X-CSRF-Token": self._client.cookies.get("heliox_csrf", "")}
        listed = self._client.get(path)
        if listed.status_code >= 400:
            raise APIError(_message(listed), listed.status_code)
        # By id, never by name: a colleague on the same computer has a key with the same name
        if any(k["id"] == earlier_id and k["is_active"] for k in listed.json()):
            path += f"/{earlier_id}/rotate"
        resp = self._client.post(
            path, json={"key_name": name, "team_id": team_id, "scope": "full"}, headers=headers
        )
        if resp.status_code >= 400:
            raise APIError(_message(resp), resp.status_code)
        return resp.json()

    def whoami(self) -> dict:
        return self._request("GET", "/me")

    def get_team(self, team_id: str) -> dict:
        return self._request("GET", f"/teams/{team_id}")

    # ── Costs ─────────────────────────────────────────────────────────────────

    def get_resources(self, days: int = 30) -> dict:
        """Spend per provider and GPU type, with the total and the period before."""
        return self._request("GET", "/costs/resources", params=_period(days))

    def get_cost_history(self, days: int = 90) -> list:
        return self._request("GET", "/costs/", params=_period(days))

    # ── Jobs ──────────────────────────────────────────────────────────────────

    def list_jobs(self, limit: int = 20, status: Optional[str] = None) -> list:
        params: dict[str, Any] = {"limit": limit}
        if status:
            params["status"] = status
        return self._request("GET", "/jobs/", params=params)["jobs"]

    def get_job(self, job_id: str) -> dict:
        return self._request("GET", f"/jobs/{job_id}")

    # ── Budgets ───────────────────────────────────────────────────────────────

    def list_budgets(self) -> list:
        return self._request("GET", "/budgets")

    def set_budget(self, project: str, environment: str, amount: float, threshold: float) -> dict:
        """Create the budget, or change it when the project already has one."""
        body = {
            "monthly_budget_usd": amount,
            "alert_thresholds": sorted({threshold / 100, 1.0}),
            "is_enabled": True,
        }
        for b in self.list_budgets():
            if b["environment"] == environment and b["project"] == project.lower().strip():
                return self._request("PUT", f"/budgets/{b['id']}", json=body)
        body.update(project=project, environment=environment)
        return self._request("POST", "/budgets", json=body)

    def get_budget_status(self) -> list:
        return self._request("GET", "/budgets/status")

    # ── Anomalies ─────────────────────────────────────────────────────────────

    def list_anomalies(self, days: int = 30) -> dict:
        return self._request("GET", "/anomalies", params={"lookback_days": days})

    # ── Integrations ──────────────────────────────────────────────────────────

    def list_integrations(self) -> list:
        result = self._request("GET", "/integrations")
        return result.get("connections", result) if isinstance(result, dict) else result

    def trigger_sync(self, integration_id: str) -> dict:
        return self._request("POST", f"/integrations/{integration_id}/sync")

    # ── Inference Tracking ────────────────────────────────────────────────────

    def get_inference_models(self) -> dict:
        return self._request("GET", "/inference/models")

    def get_inference_summary(
        self, days: int = 7, model_name: Optional[str] = None
    ) -> dict:
        params: dict[str, Any] = {"days": days}
        if model_name:
            params["model_name"] = model_name
        return self._request("GET", "/inference/summary", params=params)

    def get_inference_top(self, days: int = 7) -> dict:
        return self._request("GET", "/inference/cost-per-request", params={"days": days})



def _period(days: int) -> dict[str, str]:
    """The last `days` days, today included. The API counts days in UTC."""
    today = datetime.now(timezone.utc).date()
    return {"start_date": str(today - timedelta(days=days - 1)), "end_date": str(today)}


def _message(resp: httpx.Response) -> str:
    """What the API said went wrong, in its own words."""
    try:
        body = resp.json()
    except ValueError:
        body = {}
    if not isinstance(body, dict):
        body = {}
    text = body.get("message") or body.get("detail") or f"The Heliox API answered {resp.status_code}."
    details = body.get("details")
    if isinstance(details, list):  # a refused value: say which one and why
        text += " " + "; ".join(f"{d['loc'][-1]}: {d['msg']}" for d in details if d.get("loc"))
    return str(text)


# ── helpers ───────────────────────────────────────────────────────────────────

def _error(msg: str) -> None:
    from rich.console import Console
    from rich.text import Text
    Console(stderr=True).print("[bold red]✗[/bold red]", Text(msg))
    sys.exit(1)


def _warn(msg: str) -> None:
    from rich.console import Console
    Console(stderr=True).print(f"[yellow]⚠[/yellow]  {msg}")
