"""HLX-084: per provider per month, Heliox's total against the invoice, the difference, and a flag over 1%.

A finance buyer trusts Heliox only if its totals match the cloud bill. Figures are worked by hand.
"""

from datetime import date, timedelta
from decimal import Decimal

import pytest

from app.models.cost import CostSnapshot
from app.models.team import Team
from app.services.bill_reconciliation import delete_invoice, reconcile, set_invoice

MARCH = date(2026, 3, 1)


@pytest.fixture
def team(db_session):
    t = Team(name="Finance Team")
    db_session.add(t)
    db_session.commit()
    return t


def _spend(db_session, team, start, days, daily, provider="aws", gpu_type="a100"):
    for i in range(days):
        db_session.add(
            CostSnapshot(
                team_id=team.id,
                date=start + timedelta(days=i),
                provider=provider,
                gpu_type=gpu_type,
                cost_usd=Decimal(str(daily)),
            )
        )
    db_session.commit()


def _row(result, provider, month):
    [row] = [r for r in result.rows if r.provider == provider and r.month == month]
    return row


def _march(db_session, team):
    return reconcile(db_session, team.id, MARCH, MARCH)


def test_a_known_gap_shows_the_exact_difference_and_is_flagged(db_session, team):
    # Heliox $10,000 (10 days x $1,000) against a $10,500 invoice: -$500.00, -4.76%
    _spend(db_session, team, MARCH, 10, 1000)
    set_invoice(db_session, team.id, "aws", MARCH, Decimal("10500.00"))

    row = _row(_march(db_session, team), "aws", MARCH)

    assert row.heliox_total_usd == 10000.00
    assert row.invoice_total_usd == 10500.00
    assert row.difference_usd == -500.00
    assert row.difference_pct == -4.76
    assert row.flagged is True
    assert row.status == "mismatch"


def test_no_flag_inside_the_1_percent_tolerance(db_session, team):
    # $10,000 against $10,050: -0.50%
    _spend(db_session, team, MARCH, 10, 1000)
    set_invoice(db_session, team.id, "aws", MARCH, Decimal("10050.00"))

    row = _row(_march(db_session, team), "aws", MARCH)

    assert row.difference_pct == -0.50
    assert row.flagged is False
    assert row.status == "matched"


def test_just_over_the_tolerance_is_flagged(db_session, team):
    # $10,000 against $10,152.28: -1.50%
    _spend(db_session, team, MARCH, 10, 1000)
    set_invoice(db_session, team.id, "aws", MARCH, Decimal("10152.28"))

    row = _row(_march(db_session, team), "aws", MARCH)

    assert row.difference_pct == -1.50
    assert row.flagged is True


def test_heliox_above_the_invoice_is_flagged_too(db_session, team):
    _spend(db_session, team, MARCH, 10, 1000)
    set_invoice(db_session, team.id, "aws", MARCH, Decimal("9000.00"))

    row = _row(_march(db_session, team), "aws", MARCH)

    assert row.difference_usd == 1000.00
    assert row.difference_pct == 11.11
    assert row.flagged is True


def test_a_month_without_an_invoice_is_shown_but_not_flagged(db_session, team):
    _spend(db_session, team, MARCH, 10, 1000)

    row = _row(_march(db_session, team), "aws", MARCH)

    assert row.invoice_total_usd is None
    assert row.difference_usd is None
    assert row.flagged is False
    assert row.status == "no_invoice"


def test_an_invoice_with_no_heliox_data_is_flagged(db_session, team):
    # The bill says $2,000 and Heliox saw nothing: data is missing
    set_invoice(db_session, team.id, "gcp", MARCH, Decimal("2000.00"))

    row = _row(_march(db_session, team), "gcp", MARCH)

    assert row.heliox_total_usd == 0.0
    assert row.difference_usd == -2000.00
    assert row.flagged is True
    assert row.status == "mismatch"


def test_costs_land_in_their_calendar_month(db_session, team):
    _spend(db_session, team, date(2026, 3, 31), 1, 700)  # last day of March
    _spend(db_session, team, date(2026, 4, 1), 1, 300)  # first day of April

    result = reconcile(db_session, team.id, MARCH, date(2026, 4, 1))

    assert _row(result, "aws", MARCH).heliox_total_usd == 700.00
    assert _row(result, "aws", date(2026, 4, 1)).heliox_total_usd == 300.00


def test_providers_match_whatever_their_case(db_session, team):
    _spend(db_session, team, MARCH, 10, 1000, provider="AWS")
    set_invoice(db_session, team.id, " Aws ", MARCH, Decimal("10000.00"))

    result = _march(db_session, team)

    assert len(result.rows) == 1
    row = _row(result, "aws", MARCH)
    assert row.difference_usd == 0.0
    assert row.status == "matched"


def test_all_gpu_types_of_a_provider_are_summed(db_session, team):
    _spend(db_session, team, MARCH, 10, 1000, gpu_type="a100")
    _spend(db_session, team, MARCH, 10, 500, gpu_type="h100")
    set_invoice(db_session, team.id, "aws", MARCH, Decimal("15000.00"))

    row = _row(_march(db_session, team), "aws", MARCH)

    assert row.heliox_total_usd == 15000.00
    assert row.flagged is False


def test_entering_an_invoice_again_replaces_it_and_it_can_be_removed(db_session, team):
    _spend(db_session, team, MARCH, 10, 1000)
    set_invoice(db_session, team.id, "aws", MARCH, Decimal("12000.00"))
    set_invoice(db_session, team.id, "aws", MARCH, Decimal("10000.00"), note="corrected")

    row = _row(_march(db_session, team), "aws", MARCH)
    assert row.invoice_total_usd == 10000.00
    assert row.note == "corrected"

    assert delete_invoice(db_session, team.id, "aws", MARCH) is True
    assert _row(_march(db_session, team), "aws", MARCH).status == "no_invoice"
    assert delete_invoice(db_session, team.id, "aws", MARCH) is False


def test_another_teams_costs_and_invoices_are_separate(db_session, team):
    other = Team(name="Other Finance Team")
    db_session.add(other)
    db_session.commit()
    _spend(db_session, other, MARCH, 10, 1000)
    set_invoice(db_session, other.id, "aws", MARCH, Decimal("99999.00"))

    assert _march(db_session, team).rows == []


def test_summary_counts_flagged_months(db_session, team):
    _spend(db_session, team, MARCH, 10, 1000)
    _spend(db_session, team, MARCH, 10, 100, provider="gcp")
    set_invoice(db_session, team.id, "aws", MARCH, Decimal("10500.00"))  # flagged
    set_invoice(db_session, team.id, "gcp", MARCH, Decimal("1000.00"))  # matched

    result = _march(db_session, team)

    assert result.tolerance_pct == 1.0
    assert result.flagged_count == 1


# ── API ──────────────────────────────────────────────────────────────────────


@pytest.fixture
def client(db_session, team):
    from fastapi.testclient import TestClient

    from app.auth.rbac import require_team_admin_or_api_key
    from app.auth.team_resolution import TeamContext, verify_team_api_key_or_session
    from app.core.db import get_db
    from app.main import app

    def _get_db():
        yield db_session

    def ctx():
        return TeamContext(team_id=team.id)

    app.dependency_overrides[get_db] = _get_db
    app.dependency_overrides[require_team_admin_or_api_key] = ctx
    app.dependency_overrides[verify_team_api_key_or_session] = ctx
    try:
        yield TestClient(app)
    finally:
        for dep in (get_db, require_team_admin_or_api_key, verify_team_api_key_or_session):
            app.dependency_overrides.pop(dep, None)


def test_enter_an_invoice_and_read_the_reconciliation_over_http(client, db_session, team):
    _spend(db_session, team, date.today().replace(day=1), 1, 1000)
    month = date.today().strftime("%Y-%m")

    put = client.put("/api/v1/reconciliation/invoices", json={"provider": "aws", "month": month, "amount_usd": 1100})
    assert put.status_code == 200, put.text

    body = client.get("/api/v1/reconciliation", params={"months": 1}).json()
    [row] = body["rows"]
    assert row["month"] == f"{month}-01"
    assert row["difference_usd"] == -100.0
    assert row["flagged"] is True

    gone = client.delete("/api/v1/reconciliation/invoices", params={"provider": "aws", "month": month})
    assert gone.status_code == 204


@pytest.mark.parametrize(
    "payload",
    [
        {"provider": "aws", "month": "2026-13", "amount_usd": 10},
        {"provider": "aws", "month": "March", "amount_usd": 10},
        {"provider": "aws", "month": "2026-03", "amount_usd": -1},
        {"provider": "", "month": "2026-03", "amount_usd": 10},
    ],
)
def test_invalid_invoices_are_refused(client, payload):
    assert client.put("/api/v1/reconciliation/invoices", json=payload).status_code == 422


def test_exactly_1_percent_is_not_flagged(db_session, team):
    # $10,000 against $10,101.01: -$101.01 / $10,101.01 = -1.00%
    _spend(db_session, team, MARCH, 10, 1000)
    set_invoice(db_session, team.id, "aws", MARCH, Decimal("10101.01"))

    row = _row(_march(db_session, team), "aws", MARCH)

    assert row.difference_pct == -1.00
    assert row.flagged is False


def test_1_01_percent_is_flagged(db_session, team):
    # $10,101 against $10,000: +1.01%
    _spend(db_session, team, MARCH, 1, 10101)
    set_invoice(db_session, team.id, "aws", MARCH, Decimal("10000.00"))

    row = _row(_march(db_session, team), "aws", MARCH)

    assert row.difference_pct == 1.01
    assert row.flagged is True


def test_the_flag_follows_the_percentage_shown(db_session, team):
    # $10,100.40 against $10,000: +1.004%, shown as 1.00%
    _spend(db_session, team, MARCH, 1, "10100.40")
    set_invoice(db_session, team.id, "aws", MARCH, Decimal("10000.00"))

    row = _row(_march(db_session, team), "aws", MARCH)

    assert row.difference_pct == 1.00
    assert row.flagged is False  # a "1.00%" row is never labelled "over 1% off"


def test_changes_to_invoice_totals_are_audited(client, db_session, team):
    from app.models.audit_log import AuditLog

    client.put("/api/v1/reconciliation/invoices", json={"provider": "aws", "month": "2026-03", "amount_usd": 100})
    client.put("/api/v1/reconciliation/invoices", json={"provider": "aws", "month": "2026-03", "amount_usd": 90.5})
    assert (
        client.delete("/api/v1/reconciliation/invoices", params={"provider": "aws", "month": "2026-03"}).status_code
        == 204
    )

    events = (
        db_session.query(AuditLog)
        .filter(AuditLog.team_id == team.id, AuditLog.action.like("invoice_total_%"))
        .order_by(AuditLog.created_at)
        .all()
    )
    # compared as a set: SQLite timestamps have one-second resolution, so created_at can tie
    assert {(e.action, e.event_metadata["old_amount_usd"], e.event_metadata["new_amount_usd"]) for e in events} == {
        ("invoice_total_set", None, "100.00"),
        ("invoice_total_set", "100.00", "90.50"),
        ("invoice_total_removed", "90.50", None),
    }


def test_removing_a_missing_invoice_is_404(client):
    assert (
        client.delete("/api/v1/reconciliation/invoices", params={"provider": "aws", "month": "2026-03"}).status_code
        == 404
    )


@pytest.mark.parametrize("months", [0, 25])
def test_the_months_window_is_bounded(client, months):
    assert client.get("/api/v1/reconciliation", params={"months": months}).status_code == 422


def test_an_ingest_only_key_cannot_change_invoices(db_session, team):
    # Free teams' ingest-only key works on /ingest/* and nowhere else (no dependency overrides here)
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
        http = TestClient(app)
        headers = {"X-API-Key": raw}
        put = http.put(
            "/api/v1/reconciliation/invoices",
            json={"provider": "aws", "month": "2026-03", "amount_usd": 1},
            headers=headers,
        )
        delete = http.delete(
            "/api/v1/reconciliation/invoices", params={"provider": "aws", "month": "2026-03"}, headers=headers
        )
    finally:
        app.dependency_overrides.pop(get_db, None)
    assert put.status_code == 403
    assert delete.status_code == 403
