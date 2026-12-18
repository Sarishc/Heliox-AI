"""HLX-054: team names are unique per owner, so trying a name tells nobody what other customers use."""

import uuid

import pytest
from sqlalchemy import create_engine, text

from app.models.team import Team


def _welcome(client, name):
    return client.post("/api/v1/onboarding/welcome", json={"team_name": name, "api_key_name": "agent"})


def _create(client, name):
    return client.post("/api/v1/teams/", json={"name": name})


def _rename(client, team_id, name):
    return client.put(f"/api/v1/teams/{team_id}", json={"name": name})


def test_two_customers_can_use_the_same_team_name(pg_api):
    name = f"Research {uuid.uuid4().hex[:6]}"
    first, second = pg_api.signed_in("first"), pg_api.signed_in("second")
    assert _welcome(first, name).status_code == 201
    res = _welcome(second, name)
    assert res.status_code == 201, res.text  # before: 400 "That team name is not available"

    with pg_api.session() as db:
        assert db.query(Team).filter(Team.name == name).count() == 2


def test_one_owner_cannot_reuse_a_name_in_any_case(pg_api):
    owner = pg_api.signed_in("owner")
    name = f"Platform {uuid.uuid4().hex[:6]}"
    assert _welcome(owner, name).status_code == 201

    res = _create(owner, name.upper())
    assert res.status_code == 400
    assert res.json()["message"] == "You already have a team with this name"

    # another customer's identical name is not "already taken"
    assert _welcome(pg_api.signed_in("other"), name).status_code == 201


def test_renaming_checks_only_the_owner_s_own_teams(pg_api):
    owner, other = pg_api.signed_in("renamer"), pg_api.signed_in("neighbour")
    mine, theirs = f"Mine {uuid.uuid4().hex[:6]}", f"Theirs {uuid.uuid4().hex[:6]}"
    assert _welcome(owner, mine).status_code == 201
    assert _welcome(other, theirs).status_code == 201
    second = _create(owner, f"Second {uuid.uuid4().hex[:6]}")
    assert second.status_code in (200, 201), second.text
    second_id = second.json()["id"]

    assert _rename(owner, second_id, theirs).status_code == 200  # the neighbour's name is fine
    refused = _rename(owner, second_id, mine.lower())
    assert refused.status_code == 400
    assert refused.json()["message"] == "You already have a team with this name"
    assert _rename(owner, owner.team_id, mine).status_code == 200  # keeping its own name


@pytest.mark.parametrize("reserved", ["Acme ML Platform", "acme ml platform ", "LoadTest", "LOADTEST"])
def test_the_platform_s_own_team_names_are_reserved(pg_api, reserved):
    client = pg_api.signed_in("reserved")
    res = _welcome(client, reserved)
    assert res.status_code == 400
    assert res.json()["message"] == "Choose a different team name"
    assert _create(client, reserved).status_code == 400
    assert _rename(client, client.team_id, reserved).status_code == 400


def test_people_with_the_same_name_get_plain_team_names(pg_api):
    a, b = pg_api.signed_in("sam"), pg_api.signed_in("sam")
    with pg_api.session() as db:
        names = {db.get(Team, uuid.UUID(c.team_id)).name for c in (a, b)}
    assert names == {"Sam's Team"}  # no email-based suffix that hints at someone else's account


def test_the_demo_seed_never_takes_a_customer_team_with_the_demo_name(pg_api):
    from app.api.routes.demo import _seed_demo_team_and_user
    from app.services.team_names import DEMO_ROLE, DEMO_TEAM_NAME

    with pg_api.session() as db:
        customer = Team(name=DEMO_TEAM_NAME, monthly_budget_usd=1234)  # named before the name was reserved
        db.add(customer)
        db.commit()
        demo, _, _ = _seed_demo_team_and_user(db)
        db.commit()
        again, _, _ = _seed_demo_team_and_user(db)  # a second seed reuses the platform's team
        db.commit()
        db.refresh(customer)
        assert demo.id != customer.id and again.id == demo.id
        assert demo.platform_role == DEMO_ROLE and customer.platform_role is None
        assert customer.monthly_budget_usd == 1234


def _insert(conn, sql, **params):
    conn.execute(text(sql), params)


def test_the_migration_tags_only_the_platform_s_own_teams():
    import postgres_scratch
    from postgres_scratch import alembic, scratch_database

    if not postgres_scratch.SERVER_URL:
        pytest.skip("HELIOX_MIGRATION_TEST_SERVER_URL not set")
    with scratch_database("heliox_platform_role") as url:
        alembic(url, "upgrade", "043")
        engine = create_engine(url)
        ids = {k: uuid.uuid4() for k in ("demo", "customer", "loadtest", "customer_lt", "demo_user", "owner")}
        with engine.begin() as conn:
            for key, email in (("demo_user", "demo@heliox.ai"), ("owner", "owner@acme-ml.dev")):
                _insert(
                    conn,
                    "INSERT INTO users (id, email, hashed_password, is_active, is_platform_admin, email_verified,"
                    " created_at, updated_at) VALUES (:i, :e, 'x', true, false, true, now(), now())",
                    i=ids[key],
                    e=email,
                )
            for key, name in (
                ("demo", "Acme ML Platform"),
                ("customer", "Acme ML Platform"),
                ("loadtest", "LoadTest"),
                ("customer_lt", "LoadTest"),
            ):
                # 043 still has the unique index, so give the copies a temporary name first
                _insert(
                    conn,
                    "INSERT INTO teams (id, name, sso_enabled, created_at, updated_at)"
                    " VALUES (:i, :n, false, now(), now())",
                    i=ids[key],
                    n=name if key in ("demo", "loadtest") else f"tmp-{key}",
                )
            for team, user, role in (
                ("demo", "demo_user", "owner"),
                ("customer", "owner", "owner"),
                ("customer_lt", "owner", "owner"),
            ):
                _insert(
                    conn,
                    "INSERT INTO team_members (id, team_id, user_id, role, created_at, updated_at)"
                    " VALUES (:i, :t, :u, :r, now(), now())",
                    i=uuid.uuid4(),
                    t=ids[team],
                    u=ids[user],
                    r=role,
                )
        alembic(url, "upgrade", "044")
        with engine.begin() as conn:
            conn.execute(text("UPDATE teams SET name = 'Acme ML Platform' WHERE id = :i"), {"i": ids["customer"]})
            conn.execute(text("UPDATE teams SET name = 'LoadTest' WHERE id = :i"), {"i": ids["customer_lt"]})
            roles = dict(conn.execute(text("SELECT id, platform_role FROM teams")).all())
        assert roles[ids["demo"]] == "demo"
        assert roles[ids["loadtest"]] == "load_test"
        assert roles[ids["customer"]] is None and roles[ids["customer_lt"]] is None
        engine.dispose()


def test_the_migration_lets_two_teams_share_a_name():
    import postgres_scratch
    from postgres_scratch import alembic, scratch_database

    if not postgres_scratch.SERVER_URL:
        pytest.skip("HELIOX_MIGRATION_TEST_SERVER_URL not set")
    with scratch_database("heliox_team_names") as url:
        alembic(url, "upgrade", "044")
        engine = create_engine(url)
        with engine.begin() as conn:
            for _ in range(2):
                conn.execute(
                    text(
                        "INSERT INTO teams (id, name, sso_enabled, created_at, updated_at) "
                        "VALUES (:i, 'Research', false, now(), now())"
                    ),
                    {"i": uuid.uuid4()},
                )
            assert conn.execute(text("SELECT count(*) FROM teams WHERE name = 'Research'")).scalar() == 2
            indexes = {
                r.indexname: r.indexdef
                for r in conn.execute(text("SELECT indexname, indexdef FROM pg_indexes WHERE tablename = 'teams'"))
            }
        assert "UNIQUE" not in indexes["ix_teams_name"]
        with pytest.raises(Exception, match="used by more than one team: Research"):
            alembic(url, "downgrade", "043")
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM teams WHERE name = 'Research'"))
        engine.dispose()
        alembic(url, "downgrade", "043")
