#!/usr/bin/env python3
"""Heliox auto-stop controller: scales idle GPU workloads to zero after someone approved it in Heliox.

It runs once per cluster and only reaches out: Heliox never connects to the cluster. Every ``--interval``
seconds it reports which workloads hold GPUs and which machines exist, and gets approved work back.

What it can do is limited here, not only in Heliox:
- it only touches Deployments and StatefulSets in the namespaces it was given;
- the only change it makes is their number of replicas: to zero, or back from zero, up to ``--max-replicas``;
- it leaves alone anything annotated ``heliox.ai/auto-stop: "never"``, and anything replaced since it was reported.
"""

import argparse
import os
import signal
import sys
import time
from typing import Dict, List, Optional

import requests

from heliox_agent import AgentError, load_api_key

SERVICE_ACCOUNT = "/var/run/secrets/kubernetes.io/serviceaccount"
OPT_OUT = "heliox.ai/auto-stop"
PLURALS = {"Deployment": "deployments", "StatefulSet": "statefulsets"}
PAGE = 500


class Refused(Exception):
    """A command that will not be carried out; the message says why."""


class Kubernetes:
    def __init__(self, url: str, token_file: Optional[str], ca_file: Optional[str], http=None):
        self._url, self._token_file = url.rstrip("/"), token_file
        self._http = http or requests.Session()
        self._verify = ca_file or True

    def _request(self, method: str, path: str, **kwargs) -> Dict:
        headers = kwargs.pop("headers", {})
        if self._token_file:  # read every time: Kubernetes rotates it
            with open(self._token_file) as f:
                headers["Authorization"] = f"Bearer {f.read().strip()}"
        resp = self._http.request(method, self._url + path, headers=headers, verify=self._verify, timeout=20, **kwargs)
        if resp.status_code == 404:
            raise Refused("It no longer exists in the cluster.")
        if resp.status_code in (409, 422):
            raise Refused("It changed at the same moment. Try again.")
        if resp.status_code == 403:
            raise Refused("The controller has no permission for this. Check the chart's autoStop.namespaces.")
        resp.raise_for_status()
        return resp.json()

    def list(self, path: str) -> List[Dict]:
        items, token = [], None
        while True:
            params = {"limit": PAGE, **({"continue": token} if token else {})}
            page = self._request("GET", path, params=params)
            items += page.get("items", [])
            token = page.get("metadata", {}).get("continue")
            if not token:
                return items

    def get(self, namespace: str, plural: str, name: str) -> Dict:
        return self._request("GET", f"/apis/apps/v1/namespaces/{namespace}/{plural}/{name}")

    def scale(self, namespace: str, plural: str, name: str, replicas: int, resource_version: str) -> None:
        """resource_version makes Kubernetes refuse if the workload changed since it was read."""
        self._request(
            "PATCH",
            f"/apis/apps/v1/namespaces/{namespace}/{plural}/{name}/scale",
            headers={"Content-Type": "application/merge-patch+json"},
            json={"metadata": {"resourceVersion": resource_version}, "spec": {"replicas": replicas}},
        )


def gpus_of(pod: Dict) -> int:
    total = 0
    for container in pod["spec"].get("containers", []):
        limits = (container.get("resources") or {}).get("limits") or {}
        total += sum(int(n) for name, n in limits.items() if name == "nvidia.com/gpu" or name.startswith("nvidia.com/mig-"))
    return total


def _owner(item: Dict) -> Optional[Dict]:
    return next((o for o in item["metadata"].get("ownerReferences", []) if o.get("controller")), None)


class Controller:
    def __init__(self, kube: Kubernetes, namespaces: List[str], max_replicas: int):
        self._kube, self._namespaces, self._max = kube, namespaces, max_replicas

    def machines(self) -> List[str]:
        return [n["metadata"]["name"] for n in self._kube.list("/api/v1/nodes")]

    def workloads(self) -> List[Dict]:
        found: Dict[tuple, Dict] = {}
        for namespace in self._namespaces:
            replica_sets: Dict[str, Dict] = {}
            for pod in self._kube.list(f"/api/v1/namespaces/{namespace}/pods"):
                gpus, node = gpus_of(pod), pod["spec"].get("nodeName")
                if not gpus or not node or pod.get("status", {}).get("phase") in ("Succeeded", "Failed"):
                    continue
                owner = self._top_owner(namespace, pod, replica_sets)
                key = (namespace, owner["kind"], owner["name"])
                entry = found.setdefault(
                    key,
                    {"namespace": namespace, "kind": key[1], "name": key[2], "uid": owner["uid"], "gpus": 0, "nodes": []},
                )
                entry["gpus"] += gpus
                if node not in entry["nodes"]:
                    entry["nodes"].append(node)
        return [self._describe(entry) for entry in found.values()]

    def _top_owner(self, namespace: str, pod: Dict, replica_sets: Dict[str, Dict]) -> Dict:
        owner = _owner(pod)
        if owner is None:
            return {"kind": "Pod", "name": pod["metadata"]["name"], "uid": pod["metadata"]["uid"]}
        if owner["kind"] != "ReplicaSet":
            return owner
        name = owner["name"]
        if name not in replica_sets:
            replica_sets[name] = self._kube.get(namespace, "replicasets", name)
        return _owner(replica_sets[name]) or owner

    def _describe(self, entry: Dict) -> Dict:
        plural = PLURALS.get(entry["kind"])
        if plural is None:
            return {**entry, "replicas": 0, "blocked": "Only Deployments and StatefulSets can be stopped."}
        item = self._kube.get(entry["namespace"], plural, entry["name"])
        replicas = item["spec"].get("replicas", 1)
        return {**entry, "replicas": replicas, "blocked": self._blocked(item, replicas)}

    def _blocked(self, item: Dict, replicas: int) -> Optional[str]:
        if (item["metadata"].get("annotations") or {}).get(OPT_OUT) == "never":
            return f'Annotated {OPT_OUT}: "never".'
        if replicas > self._max:
            return f"It has more than {self._max} replicas."
        return None

    def carry_out(self, command: Dict) -> Dict:
        result = {"id": command["id"], "action": command["action"]}
        try:
            self._scale(command)
            print(f"[heliox-controller] {command['action']} {command['namespace']}/{command['name']}: done", flush=True)
            return {**result, "ok": True}
        except Refused as exc:
            message = str(exc)
        except (requests.RequestException, KeyError, ValueError) as exc:
            message = f"The cluster did not answer as expected ({type(exc).__name__})."
        print(f"[heliox-controller] {command['action']} {command['namespace']}/{command['name']}: {message}", flush=True)
        return {**result, "ok": False, "message": message}

    def _scale(self, command: Dict) -> None:
        namespace, name, plural = command["namespace"], command["name"], PLURALS.get(command["kind"])
        if namespace not in self._namespaces or plural is None or "/" in name or command["action"] not in ("stop", "start"):
            raise Refused("The controller is not set up to change this.")
        item = self._kube.get(namespace, plural, name)
        if item["metadata"]["uid"] != command["uid"]:
            raise Refused("It was replaced by a new one with the same name.")
        now = item["spec"].get("replicas", 1)
        if command["action"] == "stop":
            blocked = self._blocked(item, now)
            if blocked:
                raise Refused(blocked)
            wanted = 0
        else:
            wanted = int(command["replicas"])
            if not 1 <= wanted <= self._max:
                raise Refused(f"It would start more than {self._max} replicas.")
            if now > 0:
                return  # someone started it already: leave their number alone
        if now != wanted:
            self._kube.scale(namespace, plural, name, wanted, item["metadata"]["resourceVersion"])


def step(controller: Controller, http, url: str, headers: Dict, cluster: str, results: List[Dict]) -> List[Dict]:
    """Report once and carry out what comes back. Returns the results to send with the next report."""
    payload = {
        "cluster": cluster,
        "nodes": controller.machines(),
        "workloads": controller.workloads(),
        "results": results,
    }
    resp = http.request("POST", url, json=payload, headers=headers, timeout=20)
    if resp.status_code >= 400:
        print(f"[heliox-controller] Report rejected: HTTP {resp.status_code}: {resp.text[:300]}", flush=True)
        return results
    return [controller.carry_out(command) for command in resp.json()["commands"]]


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Heliox auto-stop controller", allow_abbrev=False)
    parser.add_argument("--endpoint", required=True, help="Heliox API base URL")
    parser.add_argument("--cluster", required=True, help="Cluster name, the same as the agent's")
    parser.add_argument("--namespace", action="append", required=True, dest="namespaces", help="May be repeated")
    parser.add_argument("--max-replicas", type=int, default=20, help="Never touch or start more than this many")
    parser.add_argument("--interval", type=int, default=60, help="Seconds between reports")
    parser.add_argument("--api-key-file", help="File with the API key (default: the HELIOX_API_KEY env var)")
    parser.add_argument("--kubernetes-url", help="For testing; default: the cluster it runs in")
    return parser.parse_args(argv)


def connect(args: argparse.Namespace, env: Dict[str, str]) -> Kubernetes:
    if args.kubernetes_url:
        return Kubernetes(args.kubernetes_url, None, None)
    if not env.get("KUBERNETES_SERVICE_HOST"):
        raise AgentError("Not running in a Kubernetes cluster")
    host, port = env["KUBERNETES_SERVICE_HOST"], env.get("KUBERNETES_SERVICE_PORT", "443")
    host = f"[{host}]" if ":" in host else host
    return Kubernetes(f"https://{host}:{port}", f"{SERVICE_ACCOUNT}/token", f"{SERVICE_ACCOUNT}/ca.crt")


def main() -> None:
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    args = parse_args()
    try:
        headers = {"X-API-Key": load_api_key(dict(os.environ), args.api_key_file)}
        controller = Controller(connect(args, dict(os.environ)), args.namespaces, args.max_replicas)
    except AgentError as exc:
        print(f"[heliox-controller] ERROR: {exc}", file=sys.stderr, flush=True)
        sys.exit(1)
    http, results = requests.Session(), []
    url = f"{args.endpoint.rstrip('/')}/api/v1/ingest/auto-stop/sync"
    print(f"[heliox-controller] Watching {', '.join(args.namespaces)} on {args.cluster}", flush=True)
    while True:
        try:
            results = step(controller, http, url, headers, args.cluster, results)
        except (Refused, requests.RequestException, KeyError, ValueError) as exc:
            print(f"[heliox-controller] Could not report, will try again: {exc}", flush=True)
        # A finished command is reported soon, so the page doesn't lag behind the cluster
        time.sleep(5 if results else args.interval)


if __name__ == "__main__":
    main()
