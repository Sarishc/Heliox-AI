"""The auto-stop controller against a stand-in for the Kubernetes API."""

import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import heliox_agent as agent  # noqa: E402
import heliox_controller as ctl  # noqa: E402


def _meta(name, uid, owner=None, **more):
    meta = {"name": name, "uid": uid, "resourceVersion": "7", **more}
    if owner:
        meta["ownerReferences"] = [{"kind": owner[0], "name": owner[1], "uid": owner[2], "controller": True}]
    return meta


def _pod(name, owner, gpus=1, node="node-1", phase="Running", resource="nvidia.com/gpu"):
    limits = {resource: str(gpus)} if gpus else {}
    return {
        "metadata": _meta(name, f"pod-{name}", owner),
        "spec": {"nodeName": node, "containers": [{"resources": {"limits": limits}}]},
        "status": {"phase": phase},
    }


class FakeKube:
    """Two pages of pods, one Deployment and one Job, in the namespace `research`."""

    def __init__(self):
        self.pods = [
            _pod("web-1", ("ReplicaSet", "web-abc", "rs-1"), gpus=2),
            _pod("web-2", ("ReplicaSet", "web-abc", "rs-1"), gpus=2, node="node-2"),
            _pod("train-1", ("Job", "train", "job-1"), gpus=8, node="node-3"),
            _pod("cpu-only", ("ReplicaSet", "web-abc", "rs-1"), gpus=0),
            _pod("finished", ("Job", "old", "job-0"), phase="Succeeded"),
        ]
        self.items = {
            "replicasets/web-abc": {"metadata": _meta("web-abc", "rs-1", ("Deployment", "web", "dep-1")), "spec": {}},
            "deployments/web": {"metadata": _meta("web", "dep-1"), "spec": {"replicas": 2}},
        }
        self.patches, self.answer = [], 200
        kube = self

        class Handler(BaseHTTPRequestHandler):
            def _send(self, status, body):
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                url = urlparse(self.path)
                if url.path == "/api/v1/nodes":
                    return self._send(200, {"items": [{"metadata": {"name": f"node-{n}"}} for n in (1, 2, 3)]})
                if url.path == "/api/v1/namespaces/research/pods":
                    second = "continue" in parse_qs(url.query)
                    page = kube.pods[3:] if second else kube.pods[:3]
                    return self._send(200, {"items": page, "metadata": {} if second else {"continue": "2"}})
                item = kube.items.get(url.path.removeprefix("/apis/apps/v1/namespaces/research/"))
                return self._send(200, item) if item else self._send(404, {})

            def do_PATCH(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                kube.patches.append((self.path, body))
                if kube.answer == 200:
                    key = self.path.removeprefix("/apis/apps/v1/namespaces/research/").removesuffix("/scale")
                    kube.items[key]["spec"]["replicas"] = body["spec"]["replicas"]
                self._send(kube.answer, {})

            def log_message(self, *args):
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    @property
    def web(self):
        return self.items["deployments/web"]


@pytest.fixture
def kube():
    fake = FakeKube()
    yield fake
    fake.server.shutdown()


@pytest.fixture
def controller(kube):
    return ctl.Controller(ctl.Kubernetes(kube.url, None, None), ["research"], max_replicas=20)


def _command(action="stop", **changes):
    base = {"id": "r1", "action": action, "namespace": "research", "kind": "Deployment", "name": "web", "uid": "dep-1"}
    return {**base, "replicas": 2, **changes}


def test_reports_what_holds_gpus_and_where(controller):
    found = {w["name"]: w for w in controller.workloads()}
    assert set(found) == {"web", "train"}
    web = found["web"]
    assert (web["kind"], web["uid"], web["replicas"], web["gpus"]) == ("Deployment", "dep-1", 2, 4)
    assert web["nodes"] == ["node-1", "node-2"] and web["blocked"] is None
    assert "Only Deployments" in found["train"]["blocked"]
    assert controller.machines() == ["node-1", "node-2", "node-3"]


def test_mig_slices_count_as_gpus():
    assert ctl.gpus_of(_pod("m", None, gpus=3, resource="nvidia.com/mig-1g.10gb")) == 3


def test_stops_and_starts_by_changing_only_the_replicas(kube, controller):
    assert controller.carry_out(_command())["ok"] is True
    path, body = kube.patches[0]
    assert path == "/apis/apps/v1/namespaces/research/deployments/web/scale"
    assert body == {"metadata": {"resourceVersion": "7"}, "spec": {"replicas": 0}}
    assert controller.carry_out(_command())["ok"] is True  # again does nothing
    assert len(kube.patches) == 1
    assert controller.carry_out(_command("start"))["ok"] is True
    assert kube.web["spec"]["replicas"] == 2


def test_start_leaves_a_running_workload_alone(kube, controller):
    kube.web["spec"]["replicas"] = 5
    assert controller.carry_out(_command("start"))["ok"] is True
    assert kube.patches == []


@pytest.mark.parametrize(
    "change",
    [
        {"namespace": "kube-system"},
        {"kind": "DaemonSet"},
        {"uid": "someone-else"},
        {"name": "gone"},
        {"name": "web/../other"},
        {"action": "delete"},
        {"action": "start", "replicas": 500},
    ],
)
def test_refuses_what_it_was_not_set_up_for(kube, controller, change):
    if change.get("action") == "start":
        kube.web["spec"]["replicas"] = 0
    result = controller.carry_out(_command(**change))
    assert result["ok"] is False and result["message"]
    assert kube.patches == []


def test_the_annotation_protects_a_workload(kube, controller):
    kube.web["metadata"]["annotations"] = {"heliox.ai/auto-stop": "never"}
    assert "never" in next(w for w in controller.workloads() if w["name"] == "web")["blocked"]
    assert controller.carry_out(_command())["ok"] is False
    assert kube.patches == []


@pytest.mark.parametrize("status, words", [(403, "permission"), (409, "same moment"), (500, "did not answer")])
def test_a_failed_change_is_reported(kube, controller, status, words):
    kube.answer = status
    result = controller.carry_out(_command())
    assert result["ok"] is False and words in result["message"]


def test_results_are_kept_until_heliox_took_them(controller):
    class Http:
        status_code, text = 503, "down"

        def request(self, *args, **kwargs):
            self.sent = kwargs["json"]
            return self

        def json(self):
            return {"commands": [_command()]}

    http, waiting = Http(), [{"id": "x"}]
    assert ctl.step(controller, http, "u", {}, "prod", waiting) == waiting
    http.status_code = 200
    [result] = ctl.step(controller, http, "u", {}, "prod", waiting)
    assert http.sent["results"] == waiting and result["ok"] is True


# ── The agent's idle clock ─────────────────────────────────────────────────────


def _sample(*busy):
    return [{"index": i, "gpu_type": "a100", "utilization": b} for i, b in enumerate(busy)]


def test_a_machine_is_idle_only_while_all_its_gpus_are():
    clock = agent.IdleClock(2, now=0)
    clock.add(_sample(0, 0), now=100)
    assert clock.payload("prod", "n", "aws", now=100)["idle_seconds"] == 100
    clock.add(_sample(0, 40), now=200)
    clock.add(_sample(0, 1), now=260)
    assert clock.payload("prod", "n", "aws", now=260)["idle_seconds"] == 60


def test_a_gpu_that_cannot_be_read_is_never_called_idle():
    clock = agent.IdleClock(2, now=0)
    clock.add(_sample(0), now=100)
    assert clock.payload("prod", "n", "aws", now=100)["idle_seconds"] is None
    clock.add(_sample(0, 0), now=160)
    assert clock.payload("prod", "n", "aws", now=160)["idle_seconds"] == 60
