"""HLX-079: integration health. Last good sync, rows imported, the last error in plain words, a stale
badge after 36 h, and a stale alert that fires once per stale episode."""

from datetime import datetime, timedelta, timezone

import pytest

from app.integrations.base import IntegrationProvider, IntegrationStatus, SyncStatus
from app.integrations.models import IntegrationConnection, IntegrationSyncRun
from app.models.alert_settings import AlertSettings
from app.models.team import Team
from app.services import integration_health
from app.services.integration_health import STALE_AFTER, alert_stale_integrations, health_summary, plain_error

NOW = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)


@pytest.fixture
def team(db_session):
    t = Team(name="Health Team")
    db_session.add(t)
    db_session.commit()
    return t


def _connection(db_session, team, *, last_ok=None, created=None, error=None, status=IntegrationStatus.ACTIVE):
    c = IntegrationConnection(
        team_id=team.id,
        provider=IntegrationProvider.AWS,
        name="AWS billing",
        config_encrypted="x",
        status=status,
        last_error=error,
        last_successful_sync_at=last_ok,
        last_sync_at=last_ok,
        created_at=created or NOW - timedelta(days=30),
    )
    db_session.add(c)
    db_session.commit()
    return c


def _run(db_session, connection, *, finished, status=SyncStatus.SUCCESS, saved=0, error=None):
    db_session.add(
        IntegrationSyncRun(
            connection_id=connection.id,
            started_at=finished - timedelta(minutes=5),
            finished_at=finished,
            status=status,
            error=error,
            metrics_json={"records_fetched": saved, "records_saved": saved, "records_skipped": 0},
        )
    )
    db_session.commit()


# ── Plain-language errors ────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "raw, expected",
    [
        (
            "An error occurred (AccessDeniedException) when calling the GetCostAndUsage operation: User: "
            "arn:aws:sts::123:assumed-role/heliox/x is not authorized to perform: ce:GetCostAndUsage",
            "AWS refused access",
        ),
        (
            "An error occurred (ExpiredToken) when calling the AssumeRole operation",
            "credentials are invalid or expired",
        ),
        ("An error occurred (InvalidClientTokenId)", "credentials are invalid or expired"),
        ("An error occurred (NoSuchBucket) when calling the ListObjectsV2 operation", "bucket"),
        (
            "403 Access Denied: BigQuery BigQuery: Permission denied while getting Drive credentials.",
            "Google Cloud refused access",
        ),
        (
            "404 Not found: Table proj:billing.gcp_billing_export_v1 was not found in location US",
            "billing export table",
        ),
        (
            "(AuthorizationFailed) The client 'abc' does not have authorization to perform action",
            "Azure refused access",
        ),
        ("AADSTS7000215: Invalid client secret provided.", "Azure credentials"),
        ("httpx.ConnectTimeout: timed out", "didn't respond in time"),
    ],
)
def test_common_errors_are_explained_in_plain_words(raw, expected):
    explained = plain_error(raw)
    assert expected in explained["message"]
    assert explained["detail"] == raw


def test_an_unknown_error_keeps_a_short_technical_detail():
    explained = plain_error("Something odd: " + "x" * 2000)
    assert explained["message"] == "The last sync failed."
    assert len(explained["detail"]) <= 300


def test_no_error_is_no_message():
    assert plain_error(None) is None


# ── Health summary ───────────────────────────────────────────────────────────


def test_a_healthy_connection_shows_its_last_sync_and_rows(db_session, team):
    c = _connection(db_session, team, last_ok=NOW - timedelta(hours=2))
    _run(db_session, c, finished=NOW - timedelta(days=1), saved=50)
    _run(db_session, c, finished=NOW - timedelta(hours=2), saved=1234)

    [item] = health_summary(db_session, team.id, now=NOW)

    assert item.last_successful_sync_at == NOW - timedelta(hours=2)
    assert item.rows_imported_last_sync == 1234
    assert item.stale is False
    assert item.health == "healthy"
    assert item.error is None


def test_a_failing_connection_shows_its_error_and_goes_stale_after_36_hours(db_session, team):
    raw = "An error occurred (ExpiredToken) when calling the AssumeRole operation"
    c = _connection(
        db_session, team, last_ok=NOW - STALE_AFTER - timedelta(minutes=1), error=raw, status=IntegrationStatus.ERROR
    )
    _run(db_session, c, finished=NOW - timedelta(hours=1), status=SyncStatus.FAILED, error=raw)

    [item] = health_summary(db_session, team.id, now=NOW)

    assert item.stale is True
    assert item.health == "stale"
    assert "credentials are invalid or expired" in item.error["message"]
    assert item.stale_hours == 36


def test_just_under_36_hours_is_not_stale(db_session, team):
    _connection(db_session, team, last_ok=NOW - STALE_AFTER + timedelta(minutes=1))
    [item] = health_summary(db_session, team.id, now=NOW)
    assert item.stale is False


def test_a_failing_but_recent_connection_is_failing_not_stale(db_session, team):
    _connection(
        db_session,
        team,
        last_ok=NOW - timedelta(hours=3),
        error="An error occurred (NoSuchBucket)",
        status=IntegrationStatus.ERROR,
    )
    [item] = health_summary(db_session, team.id, now=NOW)
    assert item.health == "failing"
    assert item.stale is False


def test_a_connection_that_never_synced_is_stale_36_hours_after_it_was_added(db_session, team):
    _connection(db_session, team, last_ok=None, created=NOW - timedelta(hours=40))
    [item] = health_summary(db_session, team.id, now=NOW)
    assert item.stale is True
    assert item.last_successful_sync_at is None
    assert item.rows_imported_last_sync is None


def test_a_new_connection_that_has_not_synced_yet_is_pending(db_session, team):
    _connection(db_session, team, last_ok=None, created=NOW - timedelta(hours=1), status=IntegrationStatus.PENDING)
    [item] = health_summary(db_session, team.id, now=NOW)
    assert item.health == "pending"
    assert item.stale is False


def test_disabled_and_deleted_connections_are_not_stale(db_session, team):
    _connection(db_session, team, last_ok=NOW - timedelta(days=10), status=IntegrationStatus.DISABLED)
    gone = _connection(db_session, team, last_ok=NOW - timedelta(days=10))
    gone.deleted_at = NOW - timedelta(days=1)
    db_session.commit()

    items = health_summary(db_session, team.id, now=NOW)

    assert [i.health for i in items] == ["disabled"]
    assert items[0].stale is False


def test_another_teams_connections_are_not_shown(db_session, team):
    other = Team(name="Other Health Team")
    db_session.add(other)
    db_session.commit()
    _connection(db_session, other, last_ok=NOW - timedelta(days=5))

    assert health_summary(db_session, team.id, now=NOW) == []


# ── Stale alert: once per stale episode ──────────────────────────────────────


@pytest.fixture
def sent(monkeypatch):
    """Records what would be delivered; the real Slack and email senders are covered elsewhere."""
    calls = []

    async def fake_deliver(db, team_id, subject, lines):
        calls.append((team_id, subject, lines))
        return True

    monkeypatch.setattr(integration_health, "_deliver", fake_deliver)
    return calls


def _alerts_on(db_session, team):
    db_session.add(AlertSettings(team_id=team.id, enable_email=True, email_recipients="ops@example.com"))
    db_session.commit()


@pytest.mark.asyncio
async def test_a_stale_source_alerts_once(db_session, team, sent):
    _alerts_on(db_session, team)
    _connection(db_session, team, last_ok=NOW - timedelta(hours=40), error="An error occurred (ExpiredToken)")

    first = await alert_stale_integrations(db_session, now=NOW)
    second = await alert_stale_integrations(db_session, now=NOW + timedelta(hours=1))
    third = await alert_stale_integrations(db_session, now=NOW + timedelta(days=2))

    assert (first, second, third) == (1, 0, 0)
    assert len(sent) == 1
    _, subject, lines = sent[0]
    assert "AWS billing" in subject
    assert any("credentials are invalid or expired" in line for line in lines)


@pytest.mark.asyncio
async def test_a_new_stale_episode_after_recovery_alerts_again(db_session, team, sent):
    _alerts_on(db_session, team)
    c = _connection(db_session, team, last_ok=NOW - timedelta(hours=40))
    assert await alert_stale_integrations(db_session, now=NOW) == 1

    c.last_successful_sync_at = NOW + timedelta(hours=1)  # recovered
    db_session.commit()
    assert await alert_stale_integrations(db_session, now=NOW + timedelta(hours=2)) == 0

    later = NOW + timedelta(hours=1) + STALE_AFTER + timedelta(hours=1)  # stale again
    assert await alert_stale_integrations(db_session, now=later) == 1
    assert len(sent) == 2


@pytest.mark.asyncio
async def test_no_alert_for_fresh_sources(db_session, team, sent):
    _alerts_on(db_session, team)
    _connection(db_session, team, last_ok=NOW - timedelta(hours=2))
    assert await alert_stale_integrations(db_session, now=NOW) == 0
    assert sent == []


@pytest.mark.asyncio
async def test_a_failed_delivery_is_retried_on_the_next_check(db_session, team, monkeypatch):
    _alerts_on(db_session, team)
    _connection(db_session, team, last_ok=NOW - timedelta(hours=40))
    outcomes = iter([False, True])

    async def flaky(db, team_id, subject, lines):
        return next(outcomes)

    monkeypatch.setattr(integration_health, "_deliver", flaky)

    assert await alert_stale_integrations(db_session, now=NOW) == 0
    assert await alert_stale_integrations(db_session, now=NOW + timedelta(hours=1)) == 1


# ── API ──────────────────────────────────────────────────────────────────────


def test_the_health_summary_endpoint_is_team_scoped(db_session, team):
    from fastapi.testclient import TestClient

    from app.auth.team_resolution import TeamContext, verify_team_api_key_or_session
    from app.core.db import get_db
    from app.main import app

    _connection(
        db_session,
        team,
        last_ok=datetime.now(timezone.utc) - timedelta(days=3),
        error="An error occurred (NoSuchBucket)",
    )
    other = Team(name="Someone Else")
    db_session.add(other)
    db_session.commit()
    _connection(db_session, other, last_ok=datetime.now(timezone.utc))

    def _get_db():
        yield db_session

    app.dependency_overrides[get_db] = _get_db
    app.dependency_overrides[verify_team_api_key_or_session] = lambda: TeamContext(team_id=team.id)
    try:
        resp = TestClient(app).get("/api/v1/integrations/health-summary")
    finally:
        app.dependency_overrides.pop(get_db, None)
        app.dependency_overrides.pop(verify_team_api_key_or_session, None)

    assert resp.status_code == 200, resp.text
    [item] = resp.json()["connections"]
    assert item["stale"] is True
    assert "bucket" in item["error"]["message"]
    assert resp.json()["stale_after_hours"] == 36


# ── Review follow-ups ────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "secret_text, secret",
    [
        ("The AWS Access Key Id AKIAIOSFODNN7EXAMPLE you provided does not exist", "AKIAIOSFODNN7EXAMPLE"),
        (
            "GET https://bucket.s3.amazonaws.com/cur.csv?X-Amz-Signature=abc123def&X-Amz-Credential=AKIA failed",
            "abc123def",
        ),
        ("Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.payload.sig was rejected", "eyJhbGciOiJIUzI1NiJ9"),
        ("POST https://user:hunter2@example.com/token failed", "hunter2"),
        ("invalid_client: client_secret=s3cr3t-value-123 is wrong", "s3cr3t-value-123"),
        ('{"private_key": "-----BEGIN PRIVATE KEY-----\nMIIEvQIBADANBg\n-----END PRIVATE KEY-----"}', "MIIEvQIBADANBg"),
    ],
)
def test_secrets_never_reach_the_shown_detail(secret_text, secret):
    explained = plain_error(secret_text)
    assert secret not in explained["detail"]
    assert "redacted" in explained["detail"]


def test_a_secret_near_the_cut_off_is_removed_before_shortening():
    raw = "x" * 290 + " AKIAIOSFODNN7EXAMPLE"
    detail = plain_error(raw)["detail"]
    assert "AKIAIOSF" not in detail


def test_a_decrypt_failure_is_explained_as_one_even_if_it_mentions_a_timeout():
    assert "saved credentials" in plain_error("Could not decrypt config after timeout")["message"]


def test_rows_imported_counts_a_partial_sync(db_session, team):
    c = _connection(db_session, team, last_ok=NOW - timedelta(hours=1))
    _run(db_session, c, finished=NOW - timedelta(hours=1), status=SyncStatus.PARTIAL, saved=77)
    [item] = health_summary(db_session, team.id, now=NOW)
    assert item.rows_imported_last_sync == 77


@pytest.mark.asyncio
async def test_the_slack_message_cannot_ping_the_channel(db_session, team, monkeypatch):
    from app.services import slack_notifications

    posted = []

    class FakeSlack:
        def __init__(self, webhook_url):
            pass

        async def _send_slack_message(self, blocks, text):
            posted.append((blocks, text))
            return True

    monkeypatch.setattr(slack_notifications, "SlackNotificationService", FakeSlack)
    monkeypatch.setattr(
        slack_notifications, "_get_team_slack_config", lambda db, t: ("https://hooks.slack.com/x", 0.0, True)
    )
    monkeypatch.setattr(slack_notifications, "_get_team_email_config", lambda db, t: ([], False))
    c = _connection(db_session, team, last_ok=NOW - timedelta(hours=40))
    c.name = "<!channel> <https://evil.example|click>"
    db_session.commit()

    assert await alert_stale_integrations(db_session, now=NOW) == 1
    [(blocks, text)] = posted
    assert "<!channel>" not in text and "<https://evil" not in text
    assert "&lt;!channel&gt;" in blocks[0]["text"]["text"]


def test_an_ingest_only_key_cannot_read_integration_health(db_session, team):
    from fastapi.testclient import TestClient

    from app.core.db import get_db
    from app.main import app
    from app.models.team_api_key import TeamAPIKey

    raw = TeamAPIKey.generate_key()
    db_session.add(TeamAPIKey(team_id=team.id, key_name="ingest", key_hash=TeamAPIKey.hash_key(raw), scope="ingest"))
    db_session.commit()

    def _get_db():
        yield db_session

    app.dependency_overrides[get_db] = _get_db
    try:
        resp = TestClient(app).get("/api/v1/integrations/health-summary", headers={"X-API-Key": raw})
    finally:
        app.dependency_overrides.pop(get_db, None)
    assert resp.status_code == 403


def test_overlapping_stale_checks_do_not_both_run(monkeypatch):
    from app.tasks import integration_tasks

    class FakeRedis:
        def __init__(self):
            self.keys = {}

        def set(self, key, value, nx=False, ex=None):
            if nx and key in self.keys:
                return None
            self.keys[key] = value
            return True

        def delete(self, key):
            self.keys.pop(key, None)

    fake = FakeRedis()
    fake.set("heliox:lock:integration-stale-check", "1", nx=True)  # another run holds the lock
    monkeypatch.setattr("app.core.cache.get_redis", lambda: fake)

    assert integration_tasks.check_stale_integrations_task.run() == {"alerts_sent": 0, "skipped": True}
