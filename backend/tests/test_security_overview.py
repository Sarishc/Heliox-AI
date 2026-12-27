"""The security overview goes to customers' security reviewers: its numbers and file names must stay true."""

import re
from pathlib import Path

import pytest

from app.auth import brute_force, sessions
from app.core.config import Settings
from app.services.team_data import RETENTION

ROOT = Path(__file__).resolve().parents[2]
OVERVIEW = (ROOT / "docs/enterprise/SECURITY_WHITEPAPER.md").read_text()


def default(name):
    return Settings.model_fields[name].default


@pytest.mark.parametrize(
    "claim",
    [
        f"Ends after {sessions.IDLE_SECONDS // 3600} hour without activity",
        f"and {sessions.MAX_SECONDS // 3600} hours after sign-in",
        f"{brute_force.LOGIN_RATE_LIMIT} attempts a minute per account and client",
        f"{brute_force.LOGIN_LOCKOUT_AFTER} failures lock the account for {default('LOGIN_LOCKOUT_MINUTES')} minutes",
        f"{default('RATE_LIMIT_MAX_REQUESTS')} requests a minute",
        f"erased after {RETENTION.days} days",
    ],
)
def test_numbers_match_the_code(claim):
    assert claim in OVERVIEW


def test_the_csrf_default_is_stated_as_it_is():
    assert ("It is **off** by default" in OVERVIEW) == (default("CSRF_PROTECTION_ENABLED") is False)


def test_every_file_it_names_exists():
    named = re.findall(r"`((?:app|tests)/[\w/]+\.py)`", OVERVIEW)
    assert len(named) > 8
    assert [name for name in named if not (ROOT / "backend" / name).exists()] == []
    links = re.findall(r"\]\(([\w./-]+\.md)\)", OVERVIEW)
    assert [link for link in links if not (ROOT / "docs/enterprise" / link).exists()] == []
