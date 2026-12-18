#!/usr/bin/env python3
"""Check a running Heliox from outside, the way a customer reaches it. Needs only Python.

    python3 scripts/synthetic_check.py --web https://app.example.com --api https://api.example.com

Set HELIOX_API_KEY to a full-access key of a test team to check signed-in reads too; it is sent to --api only.
Prints one line per check and exits 1 if any fails, so cron or an uptime service can alert on it.
"""

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request

TIMEOUT_SECONDS = 15


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None  # a redirect could send the key to another host


def fetch(url: str, key: str = "") -> tuple[int, str]:
    request = urllib.request.Request(url, headers={"X-API-Key": key} if key else {})
    opener = urllib.request.build_opener(NoRedirect)
    try:
        with opener.open(request, timeout=TIMEOUT_SECONDS) as response:
            return response.status, response.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode("utf-8", "replace")


def sign_in_page(web: str) -> None:
    status, body = fetch(f"{web}/login")
    assert status == 200, f"answered {status}"
    assert "heliox" in body.lower(), "this isn't the Heliox sign-in page"


def services(api: str) -> None:
    """Database, Redis and the background workers that sync costs and send alerts."""
    status, body = fetch(f"{api}/api/v1/health")
    checks = json.loads(body)["checks"]
    broken = [name for name, check in checks.items() if check["status"] != "ok"]
    assert status == 200 and not broken, f"answered {status}, not working: {', '.join(broken) or 'unknown'}"


def budgets(api: str, key: str) -> None:
    status, body = fetch(f"{api}/api/v1/budgets", key)
    assert status == 200, f"answered {status}"
    json.loads(body)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--web", required=True, help="address of the web app")
    parser.add_argument("--api", required=True, help="address of the API")
    args = parser.parse_args()
    web, api, key = (
        args.web.rstrip("/"),
        args.api.rstrip("/"),
        os.environ.get("HELIOX_API_KEY", ""),
    )

    checks = [
        ("sign-in page", lambda: sign_in_page(web)),
        ("services", lambda: services(api)),
    ]
    if key:
        checks.append(("read with an API key", lambda: budgets(api, key)))

    failed = False
    for name, check in checks:
        started = time.monotonic()
        try:
            check()
            result = "ok"
        except (AssertionError, OSError, ValueError, KeyError, TypeError) as error:
            failed = True
            result = f"FAILED: {error or type(error).__name__}"
        print(f"{name}: {result} ({time.monotonic() - started:.1f} s)")
    if not key:
        print("read with an API key: skipped, HELIOX_API_KEY is not set")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
