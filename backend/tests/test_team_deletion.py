"""HLX-108: an owner can download everything stored for a team, delete it, undo that for 30 days, and then it is gone."""

import enum
import io
import json
import re
import uuid
import zipfile
from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import func, insert, select, text

from app.models.billing import TeamSubscription
from app.models.deleted_teams import INCLUDE_DELETED
from app.models.team import Team
from app.services import team_data

NOW = datetime.now(timezone.utc)
SECRET = "s3cret-"


def _value(column, table):
    """Any value the column accepts."""
    kind = column.type
    if getattr(kind, "enums", None):
        return kind.enums[0]
    try:
        python = kind.python_type
    except NotImplementedError:
        return {}
    if python is uuid.UUID:
        return uuid.uuid4()
    if python is str:
        if team_data._SECRET.search(column.name):
            return SECRET + uuid.uuid4().hex
        return uuid.uuid4().hex[: min(kind.length or 32, 32)]
    if issubclass(python, enum.Enum):
        return next(iter(python))
    return {
        datetime: NOW,
        date: NOW.date(),
        bool: False,
        list: [],
        dict: {},
        bytes: uuid.uuid4().bytes,
    }.get(python, 1)


def _fill_every_table(db, team_id, user_id):
    """One row per table that holds team data. Foreign keys between them are real, so the cascades are too."""
    rows = {"teams": {"id": team_id}, "users": {"id": user_id}}
    tables = [table for table, _ in team_data.team_tables(team_id) if table.name != "teams"]
    # Value rules (CHECK) say nothing about deletion; dropped for this transaction's rows only
    checks = db.execute(
        text(
            "SELECT conrelid::regclass::text, conname FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid "
            "WHERE contype = 'c' AND t.relname = ANY(:names)"
        ),
        {"names": [table.name for table in tables]},
    ).all()
    for table, name in checks:
        db.execute(text(f'ALTER TABLE {table} DROP CONSTRAINT "{name}"'))
    for table in tables:
        row = {
            column.name: _value(column, table)
            for column in table.c
            if not column.nullable or team_data._SECRET.search(column.name)
        }
        for constraint in table.foreign_key_constraints:
            parent = rows.get(constraint.referred_table.name)
            if parent is None:
                continue
            for element in constraint.elements:
                if element.column.name in parent:
                    row[element.parent.name] = parent[element.column.name]
        if "team_id" in table.c:
            row["team_id"] = team_id
        db.execute(insert(table).values(**row))
        rows[table.name] = row
    return [table.name for table in tables]


def _count(db, table, condition):
    return db.scalar(select(func.count()).select_from(table).where(condition))


@pytest.fixture
def own_pg():
    """A database of this test's own: it drops value rules to fill every table."""
    from postgres_scratch import SERVER_URL, alembic, scratch_database
    from sqlalchemy.orm import sessionmaker

    from app.core.db import make_engine

    if not SERVER_URL:
        pytest.skip("HELIOX_MIGRATION_TEST_SERVER_URL not set")
    with scratch_database("heliox_erase") as url:
        alembic(url, "upgrade", "head")
        engine = make_engine(url)
        try:
            yield sessionmaker(bind=engine, expire_on_commit=False)
        finally:
            engine.dispose()


def _filled_team(db, name):
    team_id, user_id = uuid.uuid4(), uuid.uuid4()
    from app.models.user import User

    # Not through the ORM, which records activation steps of its own
    db.execute(insert(Team.__table__).values(id=team_id, name=name, sso_enabled=False, sso_enforce_domain=False))
    user = {"email": f"{name}@example.com", "hashed_password": SECRET, "full_name": name}
    db.execute(insert(User.__table__).values(id=user_id, **user))
    names = _fill_every_table(db, team_id, user_id)
    db.commit()
    return team_id, names


def test_export_has_every_table_and_erasing_leaves_no_row(own_pg, tmp_path, monkeypatch):
    monkeypatch.setattr(team_data.get_settings(), "REPORT_STORAGE_PATH", str(tmp_path))
    with own_pg() as db:
        ours, tables = _filled_team(db, "ours")
        theirs, _ = _filled_team(db, "theirs")
        assert len(tables) > 40
        for team_id in (ours, theirs):
            (tmp_path / str(team_id)).mkdir()
            (tmp_path / str(team_id) / "report.csv").write_text("spend")

        file = io.BytesIO()
        team_data.write_export(db, ours, file)
        archive = zipfile.ZipFile(file)
        assert {n.removesuffix(".jsonl") for n in archive.namelist()} == {*tables, "teams", "users", "export.json"}
        content = {n: archive.read(n).decode() for n in archive.namelist()}
        for name in (*tables, "teams", "users"):
            assert len(content[f"{name}.jsonl"].splitlines()) == 1, name
        everything = "".join(content.values())
        assert SECRET not in everything and str(theirs) not in everything
        assert json.loads(content["users.jsonl"])["email"] == "ours@example.com"

        conditions = {team: list(team_data.team_tables(team)) for team in (ours, theirs)}
        whole = {table.name: db.scalar(select(func.count()).select_from(table)) for table, _ in conditions[ours]}
        db.query(Team).filter(Team.id == ours).update({"deleted_at": NOW - timedelta(days=31)})
        db.commit()
        assert team_data.erase_expired_teams(db) == 1

        for table, condition in conditions[ours]:
            assert _count(db, table, condition) == 0, table.name
            # Rows found only through a parent would escape the check above, so count the table too
            assert db.scalar(select(func.count()).select_from(table)) == whole[table.name] - 1, table.name
        for table, condition in conditions[theirs]:
            assert _count(db, table, condition) == 1, table.name
        assert not (tmp_path / str(ours)).exists() and (tmp_path / str(theirs) / "report.csv").exists()


def test_every_table_is_a_teams_or_known_not_to_be():
    """A new table without a path to a team would be missing from the export and survive the erasure."""
    from app.models.base import Base

    found = {table.name for table, _ in team_data.team_tables(uuid.uuid4())}
    assert set(Base.metadata.tables) - found == {"users", "waitlist_entries"}


def test_no_credential_column_is_exported():
    kept = {
        f"{table.name}.{column.name}"
        for table, _ in team_data.team_tables(uuid.uuid4())
        for column in table.c
        if not team_data._SECRET.search(column.name)
        and re.search(r"hash|encrypt|secret|password|token|credential|private", column.name)
    }
    assert not {name for name in kept if not re.search(r"tokens(_|$)|_tokens$|token_expires_at|per_1k_tokens", name)}


def test_deleting_stops_access_at_once_and_can_be_undone(pg_api):
    client = pg_api.signed_in("leaver")
    team = f"/api/v1/teams/{client.team_id}"
    key = client.post(
        f"{team}/api-keys", json={"team_id": client.team_id, "key_name": "agent", "scope": "ingest"}
    ).json()["api_key"]
    config = {"start_date": "2026-12-01", "end_date": "2026-12-02"}
    report = client.post("/api/v1/reports", json={"name": "Monthly", "config": config}).json()
    link = client.post(f"/api/v1/reports/{report['id']}/share", json={}).json()["share_url"].rsplit("/", 1)[1]
    client.post("/api/v1/sample-data")

    def ingest():
        row = {"date": "2026-12-01", "provider": "aws", "gpu_type": "a100", "cost_usd": 5}
        return (
            pg_api.anonymous()
            .post("/api/v1/ingest/cost", json={"records": [row]}, headers={"X-API-Key": key})
            .status_code
        )

    assert ingest() == 200
    assert client.delete(team).status_code == 204

    assert client.get("/api/v1/me").json()["team_id"] == ""
    assert client.get("/api/v1/teams/").json() == []
    assert client.get(team).status_code == 403
    assert client.get("/api/v1/costs/kpis").status_code == 401
    assert client.get("/api/v1/me", headers={"X-Team-Id": client.team_id}).status_code == 403
    assert ingest() == 401
    assert pg_api.anonymous().get(f"/api/v1/share/{link}").status_code == 404
    assert client.delete(team).status_code == 403  # already deleted

    # Signing in again does not make up a new team in its place
    again = pg_api.anonymous()
    assert again.post("/api/v1/auth/login", data={"username": client.email, "password": pg_api.password}).is_success
    assert again.get("/api/v1/me").json()["team_id"] == ""

    (deleted,) = client.get("/api/v1/teams/deleted").json()
    kept = datetime.fromisoformat(deleted["erase_at"]) - datetime.fromisoformat(deleted["deleted_at"])
    assert deleted["id"] == client.team_id and kept == timedelta(days=30)

    assert client.post(f"{team}/restore").status_code == 200
    assert client.get("/api/v1/me").json()["team_id"] == client.team_id
    assert ingest() == 200
    assert pg_api.anonymous().get(f"/api/v1/share/{link}").status_code in (200, 404)
    assert client.get("/api/v1/teams/deleted").json() == []
    assert client.post(f"{team}/restore").status_code == 409
    actions = [entry["action"] for entry in client.get(f"{team}/audit-logs").json()]
    assert {"team_deleted", "team_restored"} <= set(actions)


def test_only_an_owner_exports_deletes_and_restores(pg_api):
    from app.models.team_member import TeamMember, TeamRole

    owner, admin, stranger = pg_api.signed_in("owner"), pg_api.signed_in("admin"), pg_api.signed_in("stranger")
    team = f"/api/v1/teams/{owner.team_id}"
    with pg_api.session() as db:
        admin_id = db.query(TeamMember.user_id).filter(TeamMember.team_id == uuid.UUID(admin.team_id)).scalar()
        db.add(TeamMember(team_id=uuid.UUID(owner.team_id), user_id=admin_id, role=TeamRole.ADMIN))
        db.commit()
    for other in (admin, stranger):
        assert other.get(f"{team}/export").status_code == 403
        assert other.delete(team).status_code == 403
    assert owner.delete(team).status_code == 204
    for other in (admin, stranger):
        assert other.post(f"{team}/restore").status_code == 403
        assert other.get("/api/v1/teams/deleted").json() == []

    # The owner can still take the data along
    download = owner.get(f"{team}/export")
    assert download.status_code == 200 and download.headers["content-type"] == "application/zip"
    archive = zipfile.ZipFile(io.BytesIO(download.content))
    members = [json.loads(line) for line in archive.read("team_members.jsonl").splitlines()]
    assert {m["role"].lower().rsplit(".", 1)[-1] for m in members} == {"owner", "admin"}


def test_a_paid_subscription_is_cancelled_first(pg_api):
    client = pg_api.signed_in("payer")
    team_id = uuid.UUID(client.team_id)
    with pg_api.session() as db:
        db.query(TeamSubscription).filter(TeamSubscription.team_id == team_id).delete()
        db.add(
            TeamSubscription(
                team_id=team_id,
                stripe_customer_id=f"cus_{team_id.hex}",
                stripe_subscription_id=f"sub_{team_id.hex}",
                status="active",
                plan="growth",
            )
        )
        db.commit()
    refused = client.delete(f"/api/v1/teams/{team_id}")
    assert refused.status_code == 409 and "Billing" in refused.text
    with pg_api.session() as db:
        db.query(TeamSubscription).filter(TeamSubscription.team_id == team_id).update({"cancel_at_period_end": True})
        db.commit()
    assert client.delete(f"/api/v1/teams/{team_id}").status_code == 204


def test_the_name_is_free_again_and_restoring_never_clashes(pg_api):
    client = pg_api.signed_in("namer")
    first = client.post("/api/v1/teams/", json={"name": "Research"}).json()["id"]
    client.delete(f"/api/v1/teams/{first}")
    assert client.post("/api/v1/teams/", json={"name": "Research"}).status_code == 201
    assert client.post(f"/api/v1/teams/{first}/restore").json()["name"] == "Research (restored)"


def test_erasing_waits_30_days_and_skips_restored_teams(pg_api, tmp_path, monkeypatch):
    monkeypatch.setattr(team_data.get_settings(), "REPORT_STORAGE_PATH", str(tmp_path))
    client = pg_api.signed_in("waiter")
    team_id = uuid.UUID(client.team_id)
    client.delete(f"/api/v1/teams/{team_id}")

    def exists():
        with pg_api.session() as db:
            return db.query(Team.id).execution_options(**INCLUDE_DELETED).filter(Team.id == team_id).count() == 1

    with pg_api.session() as db:
        team_data.erase_expired_teams(db, datetime.now(timezone.utc) + timedelta(days=29, hours=23))
        assert exists()
        client.post(f"/api/v1/teams/{team_id}/restore")
        team_data.erase_expired_teams(db, datetime.now(timezone.utc) + timedelta(days=31))
        assert exists()
        client.delete(f"/api/v1/teams/{team_id}")
        assert team_data.erase_expired_teams(db, datetime.now(timezone.utc) + timedelta(days=31)) >= 1
        assert not exists()


def test_background_jobs_do_not_see_a_deleted_team(pg_api):
    from app.integrations.models import IntegrationConnection, IntegrationProvider
    from app.models.alert_settings import AlertSettings
    from app.models.budget import BudgetPolicy

    client = pg_api.signed_in("jobs")
    team_id = uuid.UUID(client.team_id)
    with pg_api.session() as db:
        db.add(AlertSettings(team_id=team_id, enable_email=True, email_recipients="a@example.com"))
        db.add(
            IntegrationConnection(
                team_id=team_id, provider=next(iter(IntegrationProvider)), name="aws", config_encrypted="x"
            )
        )
        db.commit()
    budget = {"environment": "prod", "monthly_budget_usd": 1, "alert_thresholds": [0.5], "is_enabled": True}
    assert client.post("/api/v1/budgets", json=budget).status_code == 201

    def seen():
        with pg_api.session() as db:
            return [
                db.query(model).filter(model.team_id == team_id).count()
                for model in (AlertSettings, IntegrationConnection, BudgetPolicy)
            ] + [len(db.execute(select(Team.id).where(Team.id == team_id)).all())]

    assert seen() == [1, 1, 1, 1]
    client.delete(f"/api/v1/teams/{team_id}")
    assert seen() == [0, 0, 0, 0]
