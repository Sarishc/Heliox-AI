"""HLX-018: GET /anomalies?include_explain=true explains every spike, and the explain map is returned."""

from datetime import date, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.auth.security import create_access_token, get_password_hash
from app.core.db import get_db
from app.main import app
from app.models.cost import CostSnapshot
from app.models.team import Team
from app.models.team_member import TeamMember, TeamRole
from app.models.user import User


@pytest.fixture
def client(db_session: Session):
    def _get_db():
        yield db_session

    app.dependency_overrides[get_db] = _get_db
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.pop(get_db, None)


def test_each_spike_carries_its_own_explanation(client: TestClient, db_session: Session):
    team = Team(name="Explain Team")
    user = User(email="explain@example.com", hashed_password=get_password_hash("correct horse battery"), is_active=True)
    db_session.add_all([team, user])
    db_session.flush()
    db_session.add(TeamMember(team_id=team.id, user_id=user.id, role=TeamRole.OWNER))
    for days_ago in range(1, 45):
        cost = {5: "2000", 20: "1500"}.get(days_ago, "500")
        db_session.add(
            CostSnapshot(
                team_id=team.id,
                date=date.today() - timedelta(days=days_ago),
                provider="aws",
                gpu_type="a100",
                cost_usd=Decimal(cost),
            )
        )
    db_session.commit()
    token = create_access_token({"sub": user.email})

    response = client.get(
        "/api/v1/anomalies?include_explain=true&lookback_days=30", headers={"Authorization": f"Bearer {token}"}
    )

    assert response.status_code == 200
    body = response.json()
    spikes = [a for a in body["anomalies"] if a["type"] == "spend_spike"]
    assert [a["date"] for a in spikes] == [str(date.today() - timedelta(days=d)) for d in (5, 20)]
    assert [a["explain"]["value"] for a in spikes] == [2000.0, 1500.0]
    # One entry per type for older clients: the newest spike, not whichever came last.
    assert body["point_explain"]["spend_spike"]["value"] == 2000.0
    assert "1.25 * mean" in body["point_explain"]["spend_spike"]["explanation"]["formula"]
