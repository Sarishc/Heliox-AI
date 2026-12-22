"""HLX-078: when each team first reached each activation step.

The first tests save rows the way the app does (SQLite) and check each step is set once, by the
first event. The last ones run the real app and the migration on PostgreSQL.
"""

import uuid
from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine, text

from app.models.alert_settings import AlertSettings
from app.models.budget import BudgetPolicy
from app.models.cost import CostSnapshot
from app.models.team import Team
from app.models.team_activation import TeamActivation
from app.models.team_api_key import TeamAPIKey
from app.services import activation

STEP_COLUMNS = ("signed_up_at", "first_api_key_at", "first_data_at", "first_dashboard_view_at", "first_alert_at")


@pytest.fixture(autouse=True)
def _fresh_cache():
    activation.forget_cache()
    yield
    activation.forget_cache()


def _row(db, team_id) -> TeamActivation:
    db.expire_all()
    return db.get(TeamActivation, team_id)


def _team(db) -> Team:
    team = Team(name=f"Activation {uuid.uuid4().hex[:8]}")
    db.add(team)
    db.commit()
    return team


def _key(db, team, name="agent"):
    db.add(TeamAPIKey(team_id=team.id, key_name=name, key_hash=uuid.uuid4().hex, is_active=True))
    db.commit()


def _cost(db, team, day):
    db.add(CostSnapshot(team_id=team.id, date=day, provider="aws", gpu_type="a100", cost_usd=10))
    db.commit()


def test_a_new_team_records_its_sign_up_and_nothing_else(db_session):
    team = _team(db_session)
    row = _row(db_session, team.id)
    assert row.signed_up_at is not None
    assert [getattr(row, c) for c in STEP_COLUMNS[1:]] == [None, None, None, None]


def test_each_step_keeps_the_time_it_first_happened(db_session):
    team = _team(db_session)
    _key(db_session, team)
    _cost(db_session, team, date(2026, 12, 1))
    first = _row(db_session, team.id)
    key_at, data_at = first.first_api_key_at, first.first_data_at
    assert key_at is not None and data_at is not None

    # Later keys and data, even after the process forgets what it recorded, don't move the times
    activation.forget_cache()
    _key(db_session, team, "second")
    _cost(db_session, team, date(2026, 12, 2))
    later = _row(db_session, team.id)
    assert later.first_api_key_at == key_at
    assert later.first_data_at == data_at


def test_a_rolled_back_save_records_nothing(db_session):
    team = _team(db_session)
    db_session.add(TeamAPIKey(team_id=team.id, key_name="x", key_hash=uuid.uuid4().hex, is_active=True))
    db_session.flush()
    db_session.rollback()
    assert _row(db_session, team.id).first_api_key_at is None

    # and the step is still recorded once it really happens
    _key(db_session, team)
    assert _row(db_session, team.id).first_api_key_at is not None


def test_alert_settings_count_only_once_a_channel_is_on(db_session):
    team = _team(db_session)
    settings = AlertSettings(team_id=team.id, enable_slack=True, enable_email=True, email_recipients="  ")
    db_session.add(settings)
    db_session.commit()
    assert _row(db_session, team.id).first_alert_at is None

    settings.email_recipients = "ops@acme-ml.dev"
    db_session.commit()
    assert _row(db_session, team.id).first_alert_at is not None


def test_a_budget_counts_as_the_first_alert(db_session):
    team = _team(db_session)
    db_session.add(BudgetPolicy(team_id=team.id, environment="prod", monthly_budget_usd=1000))
    db_session.commit()
    assert _row(db_session, team.id).first_alert_at is not None


def test_record_writes_once_and_says_so(db_session):
    team = _team(db_session)
    assert activation.record(db_session, team.id, "first_dashboard_view") is True
    assert activation.record(db_session, team.id, "first_dashboard_view") is False  # same transaction
    db_session.commit()
    assert activation.record(db_session, team.id, "first_dashboard_view") is False
    assert activation.record(db_session, None, "first_dashboard_view") is False


def test_the_summary_gives_median_hours_after_sign_up(db_session):
    db_session.query(TeamActivation).delete()
    start = datetime(2026, 12, 1)
    for i, hours in enumerate([1, 3, 10]):
        team = _team(db_session)
        row = _row(db_session, team.id)
        row.signed_up_at = start
        row.first_api_key_at = start + timedelta(hours=hours)
        row.first_data_at = start + timedelta(hours=24) if i == 0 else None
    db_session.commit()

    result = activation.summary(db_session)
    steps = {s["step"]: s for s in result["steps"]}
    assert result["teams_signed_up"] == 3
    assert steps["first_api_key"] == {
        "step": "first_api_key",
        "teams_reached": 3,
        "teams_stopped_here": 2,
        "share_of_teams": 1.0,
        "median_hours_after_signup": 3.0,
    }
    assert steps["first_data"]["teams_reached"] == 1
    assert steps["first_data"]["median_hours_after_signup"] == 24.0
    assert steps["first_alert"]["teams_reached"] == 0
    assert steps["first_alert"]["median_hours_after_signup"] is None


def test_the_funnel_counts_where_teams_stopped(db_session):
    """HLX-116: each seeded team counts once, at the step it reached before the first one it missed."""
    db_session.query(TeamActivation).delete()
    start = datetime(2026, 12, 1)
    seeded = [
        (start, ()),
        (start, ()),
        (start, ("first_api_key_at",)),
        (start, ("first_api_key_at", "first_data_at", "first_dashboard_view_at")),
        # Looked at the dashboard before sending data: still stuck there, without data
        (start, ("first_api_key_at", "first_dashboard_view_at")),
        (start - timedelta(days=60), ("first_api_key_at", "first_data_at", "first_alert_at")),
    ]
    for signed_up, reached in seeded:
        row = _row(db_session, _team(db_session).id)
        row.signed_up_at = signed_up
        for column in STEP_COLUMNS:
            if column != "signed_up_at":
                setattr(row, column, signed_up + timedelta(hours=1) if column in reached else None)
    db_session.commit()

    def funnel(**options):
        result = activation.summary(db_session, **options)
        steps = {s["step"]: (s["teams_reached"], s["teams_stopped_here"]) for s in result["steps"]}
        return result["teams_signed_up"], result["teams_stopped_after_signup"], steps

    everyone = {"first_api_key": (4, 2), "first_data": (2, 1), "first_dashboard_view": (2, 1), "first_alert": (1, 0)}
    assert funnel() == (6, 2, everyone)
    recent = {"first_api_key": (3, 2), "first_data": (1, 0), "first_dashboard_view": (2, 1), "first_alert": (0, 0)}
    assert funnel(since=start) == (5, 2, recent)


# --- the real app and migration on PostgreSQL --------------------------------------------------


def _activation(pg_api, team_id) -> dict:
    with pg_api.session() as db:
        row = db.get(TeamActivation, uuid.UUID(team_id))
        return {c: getattr(row, c) for c in STEP_COLUMNS}


def test_a_new_customer_s_first_steps_are_recorded_through_the_api(pg_api):
    client = pg_api.signed_in("activation")
    team_id = client.team_id
    after_signup = _activation(pg_api, team_id)
    assert after_signup["signed_up_at"] is not None
    assert after_signup["first_data_at"] is None

    # a free team gets its first key from the onboarding step, which finishes the sign-up team
    res = client.post(
        "/api/v1/onboarding/welcome", json={"team_name": f"Act {uuid.uuid4().hex[:8]}", "api_key_name": "agent"}
    )
    assert res.status_code in (200, 201), res.text
    assert client.get("/api/v1/me").json()["team_id"] == team_id
    key = res.json()["api_key"]

    # data sent with the key, through the bulk upsert path
    day = str(date.today() - timedelta(days=1))
    records = [{"date": day, "provider": "aws", "gpu_type": "a100", "cost_usd": 5.0}]
    sent = pg_api.anonymous().post("/api/v1/ingest/cost", headers={"X-API-Key": key}, json={"records": records})
    assert sent.status_code == 200, sent.text

    # a free team's key only sends data: using it on the dashboard figures is refused and is not a view
    assert pg_api.anonymous().get("/api/v1/costs/kpis", headers={"X-API-Key": key}).status_code == 403
    assert _activation(pg_api, team_id)["first_dashboard_view_at"] is None

    assert client.get("/api/v1/costs/kpis").status_code == 200
    seen = _activation(pg_api, team_id)
    assert client.get("/api/v1/costs/kpis").status_code == 200
    assert _activation(pg_api, team_id) == seen

    ordered = [seen[c] for c in STEP_COLUMNS[:4]]
    assert None not in ordered
    assert ordered == sorted(ordered)


def test_only_platform_admins_see_the_funnel(pg_api):
    from app.models.user import User

    client = pg_api.signed_in("funnel")
    assert client.get("/api/v1/admin/activation").status_code == 403

    with pg_api.session() as db:
        user = db.query(User).filter(User.email == client.email).one()
        user.is_platform_admin = True
        db.commit()
    res = client.get("/api/v1/admin/activation")
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["teams_signed_up"] >= 1
    assert [s["step"] for s in body["steps"]] == ["first_api_key", "first_data", "first_dashboard_view", "first_alert"]


def test_the_migration_fills_in_existing_teams():
    import postgres_scratch
    from postgres_scratch import alembic, scratch_database

    if not postgres_scratch.SERVER_URL:
        pytest.skip("HELIOX_MIGRATION_TEST_SERVER_URL not set")
    with scratch_database("heliox_activation") as url:
        alembic(url, "upgrade", "041")
        engine = create_engine(url, connect_args={"options": "-c timezone=utc"})
        busy, quiet = uuid.uuid4(), uuid.uuid4()
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO teams (id, name, sso_enabled, created_at, updated_at) VALUES "
                    "(:b, 'Busy', false, '2026-11-01 00:00+00', now()), "
                    "(:q, 'Quiet', false, '2026-11-02 00:00+00', now())"
                ),
                {"b": busy, "q": quiet},
            )
            conn.execute(
                text(
                    "INSERT INTO team_api_keys (id, team_id, key_name, key_hash, is_active, created_at, updated_at) "
                    "VALUES (:i, :b, 'agent', 'h', true, '2026-11-01 02:00+00', now())"
                ),
                {"i": uuid.uuid4(), "b": busy},
            )
            # history sent later for an earlier day: arrival time counts, not the day it covers
            conn.execute(
                text(
                    "INSERT INTO usage_snapshots (id, team_id, date, provider, gpu_type, environment, project, "
                    "gpu_hours, allocated_gpu_hours, created_at, updated_at) VALUES "
                    "(:i, :b, '2026-11-01', 'aws', 'a100', 'prod', 'x', 1, 1, '2026-11-01 05:00+00', now()), "
                    "(:j, :b, '2026-10-01', 'aws', 'a100', 'prod', 'x', 1, 1, '2026-11-03 05:00+00', now())"
                ),
                {"i": uuid.uuid4(), "j": uuid.uuid4(), "b": busy},
            )
            conn.execute(
                text(
                    "INSERT INTO alert_settings (id, team_id, burn_rate_threshold_usd_per_day, enable_slack, "
                    "enable_email, email_recipients, created_at, updated_at) VALUES "
                    "(gen_random_uuid(), :b, 100, false, true, 'ops@acme-ml.dev', '2026-11-01 07:00', now()), "
                    "(gen_random_uuid(), :q, 100, true, false, NULL, '2026-11-02 07:00', now())"
                ),
                {"b": busy, "q": quiet},
            )
        alembic(url, "upgrade", "042")
        with engine.connect() as conn:
            rows = {r.team_id: r for r in conn.execute(text("SELECT * FROM team_activation"))}
        engine.dispose()
        b = rows[busy]
        assert b.signed_up_at == datetime(2026, 11, 1, tzinfo=timezone.utc)
        assert b.first_api_key_at == datetime(2026, 11, 1, 2, tzinfo=timezone.utc)
        assert b.first_data_at == datetime(2026, 11, 1, 5, tzinfo=timezone.utc)
        assert b.first_alert_at == datetime(2026, 11, 1, 7, tzinfo=timezone.utc)
        assert b.first_dashboard_view_at is None
        # Slack switched on with no webhook saved is not an alert
        assert rows[quiet].first_alert_at is None
        assert rows[quiet].first_api_key_at is None
        assert rows[quiet].signed_up_at == datetime(2026, 11, 2, tzinfo=timezone.utc)
        alembic(url, "downgrade", "041")


def test_a_rolled_back_savepoint_does_not_lose_the_step(db_session):
    team = _team(db_session)
    savepoint = db_session.begin_nested()
    db_session.add(CostSnapshot(team_id=team.id, date=date(2026, 12, 1), provider="aws", gpu_type="a100", cost_usd=1))
    db_session.flush()
    savepoint.rollback()

    _cost(db_session, team, date(2026, 12, 2))
    assert _row(db_session, team.id).first_data_at is not None
