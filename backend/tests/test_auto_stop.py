"""Auto-stop: nothing stops without a person's yes, and never while it is in use."""

import uuid
from datetime import timedelta

import pytest
from test_onboarding_data_received import _welcome
from test_rbac_viewer_matrix import _make_viewer_of

from app.models.auto_stop import GpuNode, StopRequest
from app.models.cost import CostSnapshot, UsageSnapshot
from app.models.team_api_key import TeamAPIKey
from app.services import auto_stop
from app.services.slack_notifications import describe_stop_request

URL = "/api/v1/auto-stop"
HOUR = 3600


class Cluster:
    """The agent and controller of one cluster, talking to the real API."""

    def __init__(self, pg_api, key, team_id, name="prod"):
        self.api, self.key, self.team_id, self.name = pg_api, key, uuid.UUID(team_id), name
        self.machines, self.running = ["node-1"], [self.workload()]

    @staticmethod
    def workload(name="notebook", **changes):
        base = {"namespace": "research", "kind": "Deployment", "name": name, "uid": "uid-1", "replicas": 2, "gpus": 4}
        return {**base, "nodes": ["node-1"], **changes}

    def post(self, path, body):
        res = self.api.anonymous().post(f"/api/v1/ingest/{path}", json=body, headers={"X-API-Key": self.key})
        assert res.status_code == 200, res.text
        return res.json()

    def idle(self, seconds, node="node-1"):
        body = {"cluster": self.name, "node": node, "provider": "aws", "gpu_type": "a100", "gpu_count": 8}
        self.post("gpu-node", {**body, "idle_seconds": seconds})

    def sync(self, *results):
        body = {"cluster": self.name, "nodes": self.machines, "workloads": self.running, "results": list(results)}
        return self.post("auto-stop/sync", body)["commands"]

    def tick(self, later=timedelta()):
        with self.api.session() as db:
            asked = len(auto_stop.tick(db, self.team_id, auto_stop.utcnow() + later))
            db.commit()
            return asked


@pytest.fixture
def team(pg_api):
    client = pg_api.signed_in("autostop")
    cluster = Cluster(pg_api, _welcome(client), client.team_id)
    assert client.put(f"{URL}/settings", json={"enabled": True, "idle_minutes": 60}).status_code == 200
    return client, cluster


def _only(client):
    body = client.get(URL).json()
    assert len(body["requests"]) == 1, body
    return body["requests"][0]


def _decide(client, decision, expect=200):
    res = client.post(f"{URL}/requests/{_only(client)['id']}/{decision}")
    assert res.status_code == expect, res.text
    return res.json()


def _approve(client, cluster):
    """Approve, and let the machine report once more that it is idle."""
    _decide(client, "approve")
    cluster.idle(2 * HOUR)


def _ask(cluster):
    cluster.idle(2 * HOUR)
    cluster.sync()
    assert cluster.tick() == 1


def test_stop_and_start_again(pg_api, team):
    client, cluster = team
    _ask(cluster)
    assert cluster.sync() == []  # not approved
    _approve(client, cluster)
    [command] = cluster.sync()
    assert {k: command[k] for k in ("action", "namespace", "name", "uid")} == {
        "action": "stop",
        "namespace": "research",
        "name": "notebook",
        "uid": "uid-1",
    }
    assert cluster.sync() == []  # handed out once
    cluster.running = []
    cluster.sync({"id": command["id"], "action": "stop", "ok": True})
    assert (_only(client)["status"], _only(client)["machines_removed"]) == ("stopped", False)
    cluster.machines = ["node-9"]
    cluster.sync()
    assert _only(client)["machines_removed"] is True

    _decide(client, "start")
    [command] = cluster.sync()
    assert (command["action"], command["replicas"]) == ("start", 2)
    cluster.sync({"id": command["id"], "action": "start", "ok": True})
    assert _only(client)["status"] == "started"


def test_work_that_began_after_the_approval_is_left_running(team):
    client, cluster = team
    _ask(cluster)
    _decide(client, "approve")
    cluster.idle(0)
    assert cluster.sync() == []
    assert _only(client)["status"] == "expired"
    assert "left running" in _only(client)["note"]


def test_a_repeated_stop_is_withdrawn_if_work_began(pg_api, team):
    client, cluster = team
    _ask(cluster)
    _approve(client, cluster)
    assert len(cluster.sync()) == 1  # taken, but the controller never answers
    with pg_api.session() as db:
        db.query(StopRequest).update({"changed_at": auto_stop.utcnow() - timedelta(minutes=5)})
        db.commit()
    assert len(cluster.sync()) == 1  # still idle: handed out again
    cluster.idle(0)
    assert cluster.sync() == []
    assert _only(client)["status"] == "expired"


def test_a_report_from_before_the_approval_is_not_enough(team):
    """Work can begin right before someone approves, when the last report still said idle."""
    client, cluster = team
    _ask(cluster)
    _decide(client, "approve")
    assert cluster.sync() == []
    assert _only(client)["status"] == "approved"
    cluster.idle(2 * HOUR)
    assert len(cluster.sync()) == 1


def test_a_short_burst_of_work_after_the_question_counts(team):
    client, cluster = team
    _ask(cluster)
    _decide(client, "approve")
    cluster.idle(4)  # worked, then idle again for a few seconds
    assert cluster.sync() == []
    assert _only(client)["status"] == "expired"


@pytest.mark.parametrize(
    "case", ["off", "busy", "not long", "unreadable", "silent", "one of two busy", "blocked", "unknown node"]
)
def test_when_heliox_does_not_ask(pg_api, team, case):
    client, cluster = team
    cluster.idle({"busy": 0, "not long": 59 * 60, "unreadable": None}.get(case, 2 * HOUR))
    if case == "off":
        client.put(f"{URL}/settings", json={"enabled": False, "idle_minutes": 60})
    if case == "one of two busy":
        cluster.idle(0, node="node-2")
    if case in ("one of two busy", "unknown node"):
        cluster.running = [cluster.workload(nodes=["node-1", "node-2"])]
    if case == "blocked":
        cluster.running = [cluster.workload(blocked="no")]
    if case == "silent":
        with pg_api.session() as db:
            db.query(GpuNode).update({"reported_at": auto_stop.utcnow() - timedelta(minutes=6)})
            db.commit()
    cluster.sync()
    assert cluster.tick() == 0


def test_keep_running_is_respected_for_a_day(team):
    client, cluster = team
    _ask(cluster)
    _decide(client, "decline")
    assert cluster.tick() == 0
    with cluster.api.session() as db:
        db.query(StopRequest).update({"changed_at": auto_stop.utcnow() - timedelta(hours=25)})
        db.commit()
    assert cluster.tick() == 1


def test_a_question_goes_away_when_work_begins_or_the_workload_is_replaced(team):
    client, cluster = team
    _ask(cluster)
    cluster.idle(0)
    assert cluster.tick() == 0
    assert _only(client)["status"] == "expired"
    _decide(client, "approve", expect=409)


def test_an_approval_does_not_wait_forever(team):
    client, cluster = team
    _ask(cluster)
    _decide(client, "approve")
    cluster.tick(later=timedelta(minutes=16))
    assert _only(client)["status"] == "failed"
    assert cluster.sync() == []


def test_a_late_result_still_counts(team):
    client, cluster = team
    _ask(cluster)
    _approve(client, cluster)
    [command] = cluster.sync()
    cluster.tick(later=timedelta(minutes=16))
    cluster.running = []
    cluster.sync({"id": command["id"], "action": "stop", "ok": True})
    assert _only(client)["status"] == "stopped"


def test_a_refusal_shows_why(team):
    client, cluster = team
    _ask(cluster)
    _approve(client, cluster)
    [command] = cluster.sync()
    cluster.sync({"id": command["id"], "action": "stop", "ok": False, "message": "No permission"})
    assert (_only(client)["status"], _only(client)["note"]) == ("failed", "No permission")


def test_savings_need_a_known_price_and_a_removed_machine(pg_api, team):
    client, cluster = team
    day = auto_stop.utcnow().date() - timedelta(days=2)
    with pg_api.session() as db:
        shared = dict(team_id=cluster.team_id, date=day, provider="aws", gpu_type="a100")
        db.add(CostSnapshot(**shared, cost_usd=192))
        db.add(UsageSnapshot(**shared, gpu_hours=10, allocated_gpu_hours=96))
        db.commit()
    _ask(cluster)
    assert _only(client)["hourly_usd"] == 8  # $2 a GPU-hour, 4 GPUs
    now = auto_stop.utcnow()
    request = StopRequest(hourly_usd=8.0, stopped_at=now - timedelta(hours=5))
    assert auto_stop.saved_usd(request, now) is None
    request.released_at = now - timedelta(hours=3)
    assert auto_stop.saved_usd(request, now) == pytest.approx(24)
    request.started_at = now - timedelta(hours=1)
    assert auto_stop.saved_usd(request, now) == pytest.approx(16)
    request.released_at, request.started_at = now - timedelta(days=90), None
    assert auto_stop.saved_usd(request, now) == pytest.approx(30 * 24 * 8)


def test_started_by_hand_ends_the_saving(pg_api, team):
    client, cluster = team
    _ask(cluster)
    _approve(client, cluster)
    [command] = cluster.sync()
    cluster.sync({"id": command["id"], "action": "stop", "ok": True})  # its pods still show for a moment
    assert _only(client)["status"] == "stopped"
    with pg_api.session() as db:
        db.query(StopRequest).update({"stopped_at": auto_stop.utcnow() - timedelta(minutes=4)})
        db.commit()
    cluster.sync()
    assert _only(client)["status"] == "started"


def test_only_a_signed_in_admin_of_the_team_decides(pg_api, team):
    client, cluster = team
    _ask(cluster)
    url = f"{URL}/requests/{_only(client)['id']}/approve"
    key = "heliox_full_scope_key_for_auto_stop"
    with pg_api.session() as db:
        db.add(TeamAPIKey(team_id=cluster.team_id, key_name="script", key_hash=TeamAPIKey.hash_key(key), scope="full"))
        db.commit()
    by_key = pg_api.anonymous().post(url, headers={"X-API-Key": key})
    assert by_key.status_code == 403 and "API keys can't" in by_key.text
    viewer = _make_viewer_of(pg_api, client.team_id)
    assert viewer.post(url).status_code == 403
    assert (viewer.get(URL).json()["can_manage"], client.get(URL).json()["can_manage"]) == (False, True)
    assert viewer.put(f"{URL}/settings", json={"enabled": False}).status_code == 403
    other = pg_api.signed_in("autostop-other")
    assert other.post(url).status_code == 404
    assert other.get(URL).json()["requests"] == []
    assert _only(client)["status"] == "pending"


def test_one_cluster_cannot_take_anothers_work(pg_api, team):
    client, cluster = team
    _ask(cluster)
    _approve(client, cluster)
    other = Cluster(pg_api, cluster.key, client.team_id, name="staging")
    other.running = []
    assert other.sync() == []
    assert len(cluster.sync()) == 1


def test_sample_requests_can_be_tried_and_leave_with_the_sample(pg_api):
    client = pg_api.signed_in("autostop-sample")
    assert client.post("/api/v1/sample-data").status_code in (200, 201)
    body = client.get(URL).json()
    assert body["enabled"] is True
    assert body["saved_usd"] == pytest.approx(3.67 * 24 * (6 + 3), rel=0.02)
    pending = next(r for r in body["requests"] if r["status"] == "pending")
    assert client.post(f"{URL}/requests/{pending['id']}/approve").json()["status"] == "stopped"
    Cluster(pg_api, _welcome(client), client.team_id).idle(60)
    assert client.get(URL).json()["requests"] == []


def test_the_question_says_what_it_is_about():
    request = StopRequest(
        name="notebook", namespace="research", cluster="prod", gpus=4, gpu_type="a100", idle_seconds=7260, hourly_usd=8
    )
    assert (
        describe_stop_request(request) == "notebook (research on prod): 4 GPUs (a100) idle for 2 hours, $8.00 an hour"
    )
