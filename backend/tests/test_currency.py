"""HLX-087: Heliox counts in US dollars. A euro amount sent to it is refused, never stored as dollars."""

import pytest

from app.services.cost_ingestion import CostIngestionService

ROW = {"date": "2026-12-01", "provider": "aws", "gpu_type": "a100", "cost_usd": 5}


@pytest.fixture
def ingest(pg_api):
    owner = pg_api.signed_in("euro")
    created = owner.post(
        f"/api/v1/teams/{owner.team_id}/api-keys",
        json={"team_id": owner.team_id, "key_name": "agent", "scope": "ingest"},
    ).json()

    def send(*records):
        return pg_api.anonymous().post(
            "/api/v1/ingest/cost", json={"records": list(records)}, headers={"X-API-Key": created["api_key"]}
        )

    return send


def test_the_api_refuses_a_batch_with_euros(ingest):
    refused = ingest(ROW, {**ROW, "gpu_type": "h100", "currency": "EUR"})
    assert refused.status_code == 422
    assert "does not convert other currencies" in refused.text
    accepted = ingest({**ROW, "currency": "usd"}, {**ROW, "gpu_type": "h100"}).json()["result"]
    assert (accepted["inserted"], accepted["updated"]) == (2, 0)  # so nothing of the refused batch was saved


def test_a_csv_row_in_euros_is_rejected_with_the_reason():
    rows, rejected = CostIngestionService.parse_csv_rows(
        "date,provider,gpu_type,cost_usd,Currency\n"
        "2026-12-01,aws,a100,5,USD\n"
        "2026-12-02,aws,a100,5,EUR\n"
        "2026-12-03,aws,a100,5,\n"
    )
    assert [row for row, _ in rows] == [2, 4]
    assert [(r.row, "EUR" in r.reason and "US dollars" in r.reason) for r in rejected] == [(3, True)]
