"""HLX-081: team admins upload cost CSVs themselves.

Acceptance: an upload with 2 bad rows imports 98 and rejects 2 with reasons; re-uploading the
same file imports 0 new rows.
"""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.auth.deps import get_current_user_optional
from app.core.db import get_db
from app.main import app
from app.models.cost import CostSnapshot
from app.models.team import Team
from app.models.team_member import TeamMember, TeamRole
from app.models.user import User

URL = "/api/v1/costs/import-csv"
HEADER = "date,provider,gpu_type,cost_usd\n"


@pytest.fixture
def client(db_session: Session):
    def _get_db():
        yield db_session

    app.dependency_overrides[get_db] = _get_db
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.pop(get_db, None)
        app.dependency_overrides.pop(get_current_user_optional, None)


def _member(db_session, role, email="m@csv.example", team=None):
    team = team or Team(name=f"CSV Team {email}")
    user = User(email=email, full_name="M", hashed_password="x", is_active=True)
    db_session.add_all([team, user])
    db_session.commit()
    db_session.add(TeamMember(team_id=team.id, user_id=user.id, role=role))
    db_session.commit()
    app.dependency_overrides[get_current_user_optional] = lambda: user
    return team


def _csv_100_with_2_bad() -> str:
    rows = [f"2026-01-{(i % 28) + 1:02d},aws,gpu{i // 28},{10 + i}.50" for i in range(98)]
    rows.insert(10, "not-a-date,aws,a100,5.00")  # file row 12
    rows.insert(50, "2026-02-01,aws,a100,-3")  # file row 52
    return HEADER + "\n".join(rows) + "\n"


def _upload(client, text, name="costs.csv"):
    return client.post(URL, files={"file": (name, text.encode(), "text/csv")})


def test_two_bad_rows_rejected_with_reasons_and_98_imported(client, db_session):
    team = _member(db_session, TeamRole.ADMIN)

    resp = _upload(client, _csv_100_with_2_bad())

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["imported"] == 98
    assert body["rejected_count"] == 2
    assert [(r["row"]) for r in body["rejected"]] == [12, 52]
    assert "Invalid date" in body["rejected"][0]["reason"]
    assert "positive" in body["rejected"][1]["reason"]
    assert db_session.query(CostSnapshot).filter(CostSnapshot.team_id == team.id).count() == 98


def test_reupload_imports_zero_new_rows(client, db_session):
    team = _member(db_session, TeamRole.OWNER)
    text = _csv_100_with_2_bad()
    assert _upload(client, text).json()["imported"] == 98

    again = _upload(client, text)

    assert again.status_code == 200
    assert again.json()["imported"] == 0
    assert again.json()["updated"] == 98
    assert db_session.query(CostSnapshot).filter(CostSnapshot.team_id == team.id).count() == 98


def test_viewer_cannot_upload(client, db_session):
    team = _member(db_session, TeamRole.VIEWER)

    resp = _upload(client, HEADER + "2026-01-01,aws,a100,5.00\n")

    assert resp.status_code == 403
    assert db_session.query(CostSnapshot).filter(CostSnapshot.team_id == team.id).count() == 0


def test_anonymous_cannot_upload(client):
    assert _upload(client, HEADER + "2026-01-01,aws,a100,5.00\n").status_code == 401


def test_team_id_column_cannot_write_into_another_team(client, db_session):
    mine = _member(db_session, TeamRole.ADMIN)
    other = Team(name="Other CSV Team")
    db_session.add(other)
    db_session.commit()
    text = (
        "date,provider,gpu_type,cost_usd,team_id\n"
        f"2026-01-01,aws,a100,5.00,{other.id}\n"
        f"2026-01-02,aws,a100,6.00,{mine.id}\n"
    )

    body = _upload(client, text).json()

    assert body["imported"] == 1
    assert body["rejected_count"] == 1
    assert db_session.query(CostSnapshot).filter(CostSnapshot.team_id == other.id).count() == 0


def test_all_rows_bad_is_a_400_listing_reasons(client, db_session):
    _member(db_session, TeamRole.ADMIN)

    resp = _upload(client, HEADER + "bad,aws,a100,5\n2026-01-01,,a100,5\n")

    assert resp.status_code == 400
    assert len(resp.json()["rejected"]) == 2


def test_missing_header_columns_is_a_400(client, db_session):
    _member(db_session, TeamRole.ADMIN)

    resp = _upload(client, "date,provider\n2026-01-01,aws\n")

    assert resp.status_code == 400
    assert "missing required columns" in resp.json()["message"]


def test_out_of_range_cost_is_one_rejected_row_and_the_rest_are_kept(client, db_session):
    team = _member(db_session, TeamRole.ADMIN)
    text = HEADER + "2026-01-01,aws,a100,5.00\n2026-01-02,aws,a100,1e12\n2026-01-03,aws,a100,7.00\n"

    body = _upload(client, text).json()

    assert body["imported"] == 2
    assert [(r["row"], "too large" in r["reason"]) for r in body["rejected"]] == [(3, True)]
    assert db_session.query(CostSnapshot).filter(CostSnapshot.team_id == team.id).count() == 2


def test_duplicate_rows_in_one_file_are_rejected_not_silently_overwritten(client, db_session):
    team = _member(db_session, TeamRole.ADMIN)
    text = HEADER + "2026-01-01,aws,a100,5.00\n2026-01-01,AWS,A100,9.00\n"

    body = _upload(client, text).json()

    assert body["imported"] == 1 and body["updated"] == 0
    assert body["rejected"] == [{"row": 3, "reason": "Duplicate of row 2"}]
    snap = db_session.query(CostSnapshot).filter(CostSnapshot.team_id == team.id).one()
    assert float(snap.cost_usd) == 5.0


def test_row_numbers_are_file_lines_and_short_rows_get_a_plain_reason(client, db_session):
    _member(db_session, TeamRole.ADMIN)
    text = HEADER + "2026-01-01,aws,a100,5.00\n\n2026-01-02,aws\n"

    body = _upload(client, text).json()

    assert body["imported"] == 1
    assert body["rejected"][0]["row"] == 4
    assert body["rejected"][0]["reason"] == "Missing gpu_type field"


def test_ingest_scoped_api_key_cannot_upload(client, db_session):
    from app.models.team_api_key import TeamAPIKey

    team = Team(name="Key Team")
    db_session.add(team)
    db_session.commit()
    raw = TeamAPIKey.generate_key()
    db_session.add(TeamAPIKey(team_id=team.id, key_name="agent", key_hash=TeamAPIKey.hash_key(raw), scope="ingest"))
    db_session.commit()

    resp = client.post(
        URL,
        files={"file": ("c.csv", (HEADER + "2026-01-01,aws,a100,5\n").encode(), "text/csv")},
        headers={"X-API-Key": raw},
    )

    assert resp.status_code == 403
    assert db_session.query(CostSnapshot).filter(CostSnapshot.team_id == team.id).count() == 0


def test_full_access_api_key_uploads_only_into_its_own_team(client, db_session):
    from app.models.team_api_key import TeamAPIKey

    team, other = Team(name="Full Key Team"), Team(name="Bystander")
    db_session.add_all([team, other])
    db_session.commit()
    raw = TeamAPIKey.generate_key()
    db_session.add(TeamAPIKey(team_id=team.id, key_name="admin", key_hash=TeamAPIKey.hash_key(raw), scope="full"))
    db_session.commit()

    resp = client.post(
        URL,
        files={"file": ("c.csv", (HEADER + "2026-01-01,aws,a100,5\n").encode(), "text/csv")},
        headers={"X-API-Key": raw},
    )

    assert resp.status_code == 200, resp.text
    assert db_session.query(CostSnapshot).filter(CostSnapshot.team_id == team.id).count() == 1
    assert db_session.query(CostSnapshot).filter(CostSnapshot.team_id == other.id).count() == 0


def test_costs_are_bounded_after_rounding(client, db_session):
    team = _member(db_session, TeamRole.ADMIN)
    text = HEADER + "2026-01-01,aws,a100,0.001\n2026-01-02,aws,a100,9999999999.995\n2026-01-03,aws,a100,0.01\n"

    body = _upload(client, text).json()

    assert body["imported"] == 1
    assert [(r["row"], r["reason"].split(",")[0]) for r in body["rejected"]] == [
        (2, "cost_usd rounds to 0.00"),
        (3, "cost_usd is too large"),
    ]
    assert float(db_session.query(CostSnapshot).filter(CostSnapshot.team_id == team.id).one().cost_usd) == 0.01


def test_too_many_rows_is_refused_and_stores_nothing(client, db_session, monkeypatch):
    team = _member(db_session, TeamRole.ADMIN)
    monkeypatch.setattr("app.api.routes.costs.CSV_IMPORT_MAX_ROWS", 2)
    text = HEADER + "".join(f"2026-01-0{d},aws,a100,5\n" for d in (1, 2, 3))

    resp = _upload(client, text)

    assert resp.status_code == 413
    assert "more than 2 rows" in resp.json()["message"]
    assert db_session.query(CostSnapshot).filter(CostSnapshot.team_id == team.id).count() == 0


def test_an_upload_is_counted_as_api_usage(client, db_session):
    from app.models.api_usage import ApiUsage

    team = _member(db_session, TeamRole.ADMIN)

    assert _upload(client, HEADER + "2026-01-01,aws,a100,5\n").status_code == 200

    usage = db_session.query(ApiUsage).filter(ApiUsage.team_id == team.id).one()
    assert (usage.endpoint, usage.count) == ("import_cost_csv", 1)
