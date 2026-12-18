"""HLX-102: /docs works under our content policy, and every example in it is a request that succeeds."""

import re
import shlex
from html import unescape
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import pytest

from app.api.reference import SECTIONS, curl
from app.models.billing import BillingPlan, SubscriptionStatus, TeamSubscription

EXAMPLES = [example for examples in SECTIONS.values() for example in examples]


@pytest.fixture
def key(pg_api):
    """A full-access key of a Growth team"""
    user = pg_api.signed_in("reference")
    with pg_api.session() as db:
        db.add(
            TeamSubscription(
                team_id=UUID(user.team_id),
                stripe_customer_id=f"cus_{uuid4().hex}",
                plan=BillingPlan.GROWTH,
                status=SubscriptionStatus.ACTIVE,
            )
        )
        db.commit()
    created = user.post(f"/api/v1/teams/{user.team_id}/api-keys", json={"key_name": "r", "team_id": user.team_id})
    assert created.status_code == 200, created.text
    return created.json()["api_key"]


def _send(http, command, key):
    """Sends what the curl command on the page says."""
    words = iter(shlex.split(command.replace("\\\n", " ").replace("$HELIOX_API_KEY", key)))
    assert next(words) == "curl"
    method, url, headers, body = "GET", None, {}, None
    for word in words:
        if word == "-X":
            method = next(words)
        elif word == "-H":
            name, value = next(words).split(": ", 1)
            headers[name] = value
        elif word == "-d":
            body = next(words)
        else:
            url = urlsplit(word)
    return http.request(method, f"{url.path}?{url.query}", headers=headers, content=body)


def test_every_example_on_the_page_works(pg_api, key):
    http = pg_api.anonymous()
    page = unescape(http.get("/docs").text)
    shown = [
        c for c in re.findall(r"<pre tabindex=0><code>(.*?)</code></pre>", page, re.DOTALL) if c.startswith("curl")
    ]
    assert len(shown) == len(EXAMPLES)

    failed = []
    for example, command in zip(EXAMPLES, shown):
        answer = _send(http, command, key)
        if answer.status_code >= 300:
            failed.append((example.method, example.path, answer.status_code, answer.text[:200]))
    assert not failed, "\n".join(map(str, failed))

    total = http.get("/api/v1/costs/total?start_date=2026-12-01&end_date=2026-12-15", headers={"X-API-Key": key})
    assert "250.5" in total.text  # the cost that the example sent


def test_the_page_needs_nothing_that_the_content_policy_blocks(pg_api):
    answer = pg_api.anonymous().get("/docs")
    assert answer.status_code == 200
    assert "script-src 'self'" in answer.headers["content-security-policy"]
    assert "<script" not in answer.text and "<link" not in answer.text and "src=" not in answer.text


def test_redoc_leads_to_the_page(pg_api):
    answer = pg_api.anonymous().get("/redoc", follow_redirects=False)
    assert (answer.status_code, answer.headers["location"]) == (307, "/docs")


def test_fields_come_from_the_code(pg_api):
    page = pg_api.anonymous().get("/docs").text
    assert "<code>metrics[].allocated_gpu_hours</code>" in page
    assert "<code>lookback_days</code>" in page
    assert "/admin/" not in page  # only what customers can call


def test_curl_quotes_the_address():
    example = next(e for e in EXAMPLES if e.path == "/costs/total")
    assert curl(example, "https://api.example.com").startswith('curl "https://api.example.com/api/v1/costs/total?start')
