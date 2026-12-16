"""HLX-086: a restated day replaces the old figure once, and KPIs say how current the data is."""

from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace

from app.api.routes.costs import get_cost_kpis
from app.models.cost import CostSnapshot
from app.models.team import Team
from app.services.cost_ingestion import CostDataRecord, CostIngestionService


def _team(db):
    team = Team(name="Freshness Team")
    db.add(team)
    db.commit()
    return team


def _record(team, day, cost):
    return CostDataRecord(team_id=str(team.id), date=day, provider="aws", gpu_type="a100", cost_usd=Decimal(cost))


def _total(db, team):
    rows = db.query(CostSnapshot).filter(CostSnapshot.team_id == team.id).all()
    return len(rows), sum(r.cost_usd for r in rows)


def test_reingesting_a_restated_day_updates_the_total_once(db_session):
    team = _team(db_session)
    day = date.today()
    service = CostIngestionService(db_session)

    first = service.ingest_cost_records(records=[_record(team, day, "100.00")])
    assert (first.inserted, first.updated) == (1, 0)

    # Cloud bills are restated for ~72 h: the same day arrives again with a new amount.
    second = service.ingest_cost_records(records=[_record(team, day, "130.00")])
    assert (second.inserted, second.updated) == (0, 1)

    count, total = _total(db_session, team)
    assert count == 1
    assert total == Decimal("130.00")  # replaced, not 230.00

    # Sending the identical figure again changes nothing.
    service.ingest_cost_records(records=[_record(team, day, "130.00")])
    assert _total(db_session, team) == (1, Decimal("130.00"))


def test_kpis_report_the_date_the_data_runs_through(db_session):
    team = _team(db_session)
    newest = date.today() - timedelta(days=2)
    service = CostIngestionService(db_session)
    service.ingest_cost_records(
        records=[_record(team, newest - timedelta(days=5), "50.00"), _record(team, newest, "60.00")]
    )

    kpis = get_cost_kpis(db=db_session, api_key=SimpleNamespace(team_id=team.id))

    assert kpis, "expected KPIs for a team with data"
    assert {k["asOf"] for k in kpis} == {newest.isoformat()}


def test_kpis_for_a_team_without_data_stay_empty(db_session):
    team = _team(db_session)
    assert get_cost_kpis(db=db_session, api_key=SimpleNamespace(team_id=team.id)) == []
