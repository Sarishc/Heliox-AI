#!/usr/bin/env python3
"""Heliox agent: sample GPU utilization with NVML and report busy GPU-hours to Heliox.

Every ``--sample-seconds`` the agent reads each GPU's utilization. Every
``--interval`` seconds it sends, per GPU, to ``POST /api/v1/ingest/usage``:

- ``gpu_hours``: busy GPU-hours = average utilization x elapsed time
- ``allocated_gpu_hours``: elapsed time, since the GPU was present and powered

Heliox measures idle waste as cost x (1 - busy / allocated).

The API key is read from ``HELIOX_API_KEY`` or ``--api-key-file``, never from
the command line, so it doesn't show up in ``ps`` output or pod specs.
"""

import argparse
import json
import os
import signal
import sys
import time
from collections import deque
from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple

import requests

from dcgm import DcgmSource, Share, shares_of

METADATA_TIMEOUT_SECONDS = 0.5
IDLE_PERCENT = 1.0  # at or below this a sample counts as idle
MAX_UNSENT_REPORTS = 24 * 60  # a day at the default interval; the oldest go first

# Rough on-demand $/GPU-hour, used only with --send-costs. Real spend should come
# from a cloud billing connector; don't enable both or costs are counted twice.
PRICING_TABLE = {
    "a100": {"aws": 3.75, "gcp": 3.30, "azure": 3.60, "on-prem": 3.50},
    "h100": {"aws": 4.90, "gcp": 4.50, "azure": 4.80, "on-prem": 4.70},
    "v100": {"aws": 2.50, "gcp": 2.20, "azure": 2.40, "on-prem": 2.30},
    "mock-gpu": {"on-prem": 1.00},
}


class AgentError(Exception):
    """A configuration or environment problem the agent can't run past."""


# ── GPU readers ────────────────────────────────────────────────────────────────


def decode_gpu_name(raw) -> str:
    """pynvml returns bytes in older releases and str in current ones."""
    return raw.decode("utf-8") if isinstance(raw, bytes) else str(raw)


def normalize_gpu_name(name: str) -> str:
    lowered = name.lower()
    for known in ("a100", "h100", "v100"):
        if known in lowered:
            return known
    return lowered.replace(" ", "-")


class NvmlReader:
    def __init__(self, pynvml, dcgm: Optional[DcgmSource] = None):
        self._nvml, self._dcgm = pynvml, dcgm
        self.gpu_count = pynvml.nvmlDeviceGetCount()
        self._unreadable: set = set()  # told about once, not at every sample
        self._handles = [
            pynvml.nvmlDeviceGetHandleByIndex(i)
            for i in range(pynvml.nvmlDeviceGetCount())
        ]
        if not self._handles:
            raise AgentError("NVML found no GPUs on this node")
        self._types = [normalize_gpu_name(decode_gpu_name(pynvml.nvmlDeviceGetName(h))) for h in self._handles]

        self._uuids = [decode_gpu_name(pynvml.nvmlDeviceGetUUID(h)) for h in self._handles] if dcgm else []

    def read(self) -> List[Dict]:
        """GPUs whose utilization can't be read (one split with MIG, without DCGM) are left out, not sent as idle."""
        readings = []
        known = self._dcgm.gpus(time.monotonic()) if self._dcgm else {}
        for i, handle in enumerate(self._handles):
            try:
                busy = float(self._nvml.nvmlDeviceGetUtilizationRates(handle).gpu)
                problem = ""
            except self._nvml.NVMLError as e:
                busy, problem = None, str(e)
            shares = shares_of(known.get(self._uuids[i]) if self._dcgm else None, self._types[i], busy)
            if shares is None:
                if i not in self._unreadable:
                    self._unreadable.add(i)
                    print(
                        f"[heliox-agent] GPU {i} ({self._types[i]}) doesn't report utilization, so it isn't measured. {problem}",
                        flush=True,
                    )
                continue
            self._unreadable.discard(i)
            readings.append(
                {
                    "index": i,
                    "gpu_type": self._types[i],
                    # The busiest part decides whether the machine is idle: a small part must not be averaged away
                    "utilization": max(share.busy for share in shares),
                    "shares": shares,
                }
            )
        return readings


class MockReader:
    """Fake GPU for local testing, 50% busy unless told otherwise. Used only when --mock is passed."""

    gpu_count = 1

    def __init__(self, utilization: float = 50.0):
        self._utilization = utilization

    def read(self) -> List[Dict]:
        return [{"index": 0, "gpu_type": "mock-gpu", "utilization": self._utilization}]


def open_reader(mock: bool, mock_utilization: float = 50.0, dcgm: Optional[DcgmSource] = None):
    """Return a GPU reader. Without --mock, a missing or broken NVML is fatal."""
    if mock:
        return MockReader(mock_utilization)
    try:
        import pynvml
    except ImportError as exc:
        raise AgentError("NVML library (pynvml) is not installed; install nvidia-ml-py or pass --mock") from exc
    try:
        pynvml.nvmlInit()
    except Exception as exc:
        raise AgentError(
            f"NVML failed to initialize ({exc}). Is the NVIDIA driver visible to this container? "
            "On Kubernetes, use the NVIDIA container runtime with NVIDIA_VISIBLE_DEVICES=all."
        ) from exc
    return NvmlReader(pynvml, dcgm)


# ── Turning samples into busy GPU-hours ────────────────────────────────────────


class IntervalAccumulator:
    """Collects utilization samples per GPU, and per project that shares it, and converts them to GPU-hours."""

    def __init__(self):
        self._samples: Dict[int, List[List[Share]]] = {}
        self._types: Dict[int, str] = {}

    def add(self, samples: List[Dict]) -> None:
        for s in samples:
            shares = s.get("shares") or [Share(None, 1.0, s["utilization"])]
            self._samples.setdefault(s["index"], []).append(shares)
            self._types[s["index"]] = s["gpu_type"]

    def flush(self, elapsed_seconds: float) -> List[Dict]:
        result = []
        for index, samples in sorted(self._samples.items()):
            hours = elapsed_seconds / 3600.0 / len(samples)
            by_project: Dict[Optional[str], Tuple[float, float]] = {}
            for share in (share for shares in samples for share in shares):
                busy, held = by_project.get(share.project, (0.0, 0.0))
                by_project[share.project] = (busy + share.size * share.busy / 100.0, held + share.size)
            # The GPU was present and powered for the whole interval: that's the paid capacity
            for project, (busy, held) in sorted(by_project.items(), key=lambda item: item[0] or ""):
                entry = {
                    "gpu_type": self._types[index],
                    "gpu_hours": round(busy * hours, 6),
                    "allocated_gpu_hours": round(held * hours, 6),
                }
                result.append({**entry, "project": project} if project else entry)
        self._samples.clear()
        return result


class IdleClock:
    """How long every GPU of this machine has been idle, for auto-stop.

    It starts at zero when the agent starts, and any GPU that is busy or can't be read resets it: a machine
    is only called idle when all of it was seen idle all the time.
    """

    def __init__(self, gpu_count: int, now: float):
        self._gpu_count = gpu_count
        self._since = now
        self._readable = True
        self._type = "unknown"

    def add(self, samples: List[Dict], now: float) -> None:
        self._readable = len(samples) == self._gpu_count
        if samples:
            self._type = samples[0]["gpu_type"]
        if not self._readable or any(s["utilization"] > IDLE_PERCENT for s in samples):
            self._since = now

    def idle_for(self, now: float) -> float:
        return now - self._since

    def payload(self, cluster: str, node: str, provider: str, now: float) -> Dict:
        return {
            "cluster": cluster,
            "node": node,
            "provider": provider,
            "gpu_type": self._type,
            "gpu_count": self._gpu_count,
            "idle_seconds": int(now - self._since) if self._readable else None,
        }


def build_usage_payload(gpu_hours: List[Dict], provider: str, tags: Dict, now: datetime) -> Dict:
    return {
        "metrics": [
            {
                "timestamp": now.isoformat(),
                "provider": provider,
                "gpu_type": g["gpu_type"],
                "gpu_hours": g["gpu_hours"],
                "allocated_gpu_hours": g["allocated_gpu_hours"],
                # The namespace that holds the GPU, unless the agent was given a project
                "tags": {"project": g["project"], **tags} if g.get("project") else tags,
            }
            for g in gpu_hours
        ]
    }


def build_cost_payload(gpu_hours: List[Dict], provider: str, now: datetime) -> Optional[Dict]:
    records = []
    for g in gpu_hours:
        hourly_rate = PRICING_TABLE.get(g["gpu_type"], {}).get(provider)
        # A powered GPU is billed whether busy or idle
        cost_usd = round((hourly_rate or 0) * g["allocated_gpu_hours"], 4)
        if cost_usd > 0:
            records.append(
                {"date": now.date().isoformat(), "provider": provider, "gpu_type": g["gpu_type"], "cost_usd": cost_usd}
            )
    return {"records": records} if records else None


# ── Configuration ──────────────────────────────────────────────────────────────


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    # allow_abbrev=False: otherwise the removed --api-key flag would silently match --api-key-file
    parser = argparse.ArgumentParser(description="Heliox GPU usage agent", allow_abbrev=False)
    parser.add_argument("--endpoint", required=True, help="Heliox API base URL, e.g. http://localhost:8000")
    parser.add_argument(
        "--api-key-file", help="File containing the team API key (default: read the HELIOX_API_KEY env var)"
    )
    parser.add_argument("--interval", type=int, default=60, help="Seconds between reports (default 60)")
    parser.add_argument("--sample-seconds", type=int, default=5, help="Seconds between GPU samples (default 5)")
    parser.add_argument(
        "--provider",
        type=lambda name: name.strip().lower(),
        help="Cloud provider as on your bill (aws, gcp, azure, nebius, coreweave, on-prem, ...); auto-detected from instance metadata when omitted",
    )
    parser.add_argument(
        "--dcgm-url",
        help="NVIDIA DCGM exporter on this machine, e.g. http://localhost:9400/metrics. Needed to measure GPUs that "
        "are split with MIG; on Kubernetes it also splits GPU-hours by namespace",
    )
    parser.add_argument("--mock", action="store_true", help="Report a fake GPU instead of reading NVML")
    parser.add_argument("--mock-utilization", type=float, default=50.0, help="With --mock: how busy the fake GPU is")
    parser.add_argument(
        "--cluster", help="Cluster name; with it, the agent also reports how long this machine has been idle"
    )
    parser.add_argument(
        "--send-costs",
        action="store_true",
        help="Also send cost estimates from a built-in price table. Leave off if a cloud billing "
        "integration is connected, or costs are counted twice.",
    )
    parser.add_argument("--tags", default="{}", help='JSON tags, e.g. \'{"cluster": "prod-us-east"}\'')
    parser.add_argument("--environment", help="Environment tag (prod/staging/dev)")
    parser.add_argument("--project", help="Project tag (cost center identifier)")
    return parser.parse_args(argv)


def load_api_key(env: Dict[str, str], api_key_file: Optional[str]) -> str:
    if api_key_file:
        with open(api_key_file) as f:
            key = f.read().strip()
    else:
        key = env.get("HELIOX_API_KEY", "").strip()
    if not key:
        raise AgentError("No API key: set HELIOX_API_KEY or pass --api-key-file")
    return key


def build_tags(args: argparse.Namespace, env: Dict[str, str]) -> Dict:
    try:
        tags = json.loads(args.tags)
    except json.JSONDecodeError as exc:
        raise AgentError(f"--tags is not valid JSON: {exc}") from exc
    if args.environment:
        tags["environment"] = args.environment
    if args.cluster:
        tags["cluster"] = args.cluster
    if args.project:
        tags["project"] = args.project
    # Set from the downward API (spec.nodeName) in the Helm chart
    if env.get("NODE_NAME"):
        tags["node"] = env["NODE_NAME"]
    return tags


def detect_provider(http) -> str:
    """Identify the cloud from its instance-metadata service; 'on-prem' if none answers."""
    probes = [
        ("aws", "PUT", "http://169.254.169.254/latest/api/token", {"X-aws-ec2-metadata-token-ttl-seconds": "60"}),
        (
            "gcp",
            "GET",
            "http://metadata.google.internal/computeMetadata/v1/project/project-id",
            {"Metadata-Flavor": "Google"},
        ),
        ("azure", "GET", "http://169.254.169.254/metadata/instance?api-version=2021-02-01", {"Metadata": "true"}),
    ]
    for provider, method, url, headers in probes:
        try:
            if http.request(method, url, headers=headers, timeout=METADATA_TIMEOUT_SECONDS).status_code == 200:
                return provider
        except Exception:
            continue
    return "on-prem"


def resolve_provider(args: argparse.Namespace, http) -> str:
    return args.provider or detect_provider(http)


# ── Main loop ──────────────────────────────────────────────────────────────────


def post(http, url: str, payload: Dict, headers: Dict, what: str) -> bool:
    """Send one report. False means that Heliox certainly didn't take it, so it can be sent again.

    Reports add up on the server. After a timeout or an unclear error the report may have arrived,
    and sending it twice would count its hours twice, so those are not repeated.
    """
    try:
        resp = http.request("POST", url, json=payload, headers=headers, timeout=10)
        if resp.status_code in (429, 503):
            print(f"[heliox-agent] {what} not taken: HTTP {resp.status_code}; will send it again", flush=True)
            return False
        if resp.status_code >= 400:
            print(f"[heliox-agent] {what} rejected: HTTP {resp.status_code}: {resp.text}", flush=True)
        else:
            print(f"[heliox-agent] Sent {what}", flush=True)
    except requests.ConnectionError as exc:
        print(f"[heliox-agent] Could not reach Heliox, will send {what} again: {exc}", flush=True)
        return False
    except requests.RequestException as exc:
        print(f"[heliox-agent] Failed to send {what}: {exc}", flush=True)
    return True


class Outbox:
    """Reports waiting to be sent, oldest first. An outage at Heliox doesn't lose the hours measured in it."""

    def __init__(self, http, headers: Dict):
        self._http, self._headers = http, headers
        self._waiting = deque(maxlen=MAX_UNSENT_REPORTS)

    def add(self, url: str, payload: Dict, what: str) -> None:
        self._waiting.append((url, payload, what))

    def send(self) -> None:
        while self._waiting:
            url, payload, what = self._waiting[0]
            if not post(self._http, url, payload, self._headers, what):
                return  # still down: keep the rest for the next report
            self._waiting.popleft()


def run(args: argparse.Namespace, env: Dict[str, str]) -> None:
    api_key = load_api_key(env, args.api_key_file)
    tags = build_tags(args, env)
    reader = open_reader(args.mock, args.mock_utilization, DcgmSource(args.dcgm_url) if args.dcgm_url else None)
    http = requests.Session()
    provider = resolve_provider(args, http)
    base = args.endpoint.rstrip("/")
    headers = {"X-API-Key": api_key, "Content-Type": "application/json"}
    print(f"[heliox-agent] Reporting as provider={provider} every {args.interval}s", flush=True)

    acc = IntervalAccumulator()
    outbox = Outbox(http, headers)
    interval_start = time.monotonic()
    idle = IdleClock(reader.gpu_count, interval_start)
    node = env.get("NODE_NAME")

    def report(elapsed: float) -> None:
        gpu_hours = acc.flush(elapsed_seconds=elapsed)
        if not gpu_hours:
            return
        now = datetime.now(timezone.utc)
        outbox.add(f"{base}/api/v1/ingest/usage", build_usage_payload(gpu_hours, provider, tags, now), "usage")
        if args.send_costs:
            cost_payload = build_cost_payload(gpu_hours, provider, now)
            if cost_payload:
                outbox.add(f"{base}/api/v1/ingest/cost", cost_payload, "cost estimates")

    def report_idle_time() -> None:
        if args.cluster and node:  # only the latest counts, so it is never sent late
            state = idle.payload(args.cluster, node, provider, time.monotonic())
            post(http, f"{base}/api/v1/ingest/gpu-node", state, headers, "idle time")

    try:
        while True:
            samples = reader.read()
            acc.add(samples)
            was_idle = idle.idle_for(time.monotonic()) >= args.interval
            idle.add(samples, time.monotonic())
            if was_idle and idle.idle_for(time.monotonic()) < 1:
                report_idle_time()  # work began: say so now, so nobody stops it
            time.sleep(args.sample_seconds)
            elapsed = time.monotonic() - interval_start
            if elapsed < args.interval:
                continue
            interval_start = time.monotonic()
            report(elapsed)
            outbox.send()
            report_idle_time()
    except SystemExit:  # SIGTERM: a node that drains still reports its last minute
        report(time.monotonic() - interval_start)
        outbox.send()
        raise


def install_signal_handlers() -> None:
    """Exit promptly on SIGTERM; as PID 1 in a container Python would otherwise ignore it."""

    def _exit(signum, frame):
        print("[heliox-agent] Received SIGTERM, exiting", flush=True)
        sys.exit(0)

    signal.signal(signal.SIGTERM, _exit)


def main() -> None:
    install_signal_handlers()
    args = parse_args()
    try:
        run(args, dict(os.environ))
    except AgentError as exc:
        print(f"[heliox-agent] ERROR: {exc}", file=sys.stderr, flush=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
