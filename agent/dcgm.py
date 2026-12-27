"""Who shares a GPU, and how busy each part is, read from NVIDIA's DCGM exporter on the same machine.

NVML can't tell how busy a GPU is once it is split with MIG. The exporter can, per MIG instance, and on Kubernetes
it also names the pod that holds each GPU or instance. https://github.com/NVIDIA/dcgm-exporter
"""

import re
from typing import Dict, List, NamedTuple, Optional

import requests

FRESH_SECONDS = 60
READ_EVERY_SECONDS = 15

# Names since version 4.3 end in _RATIO; the older engine metric is a ratio as well
_ENGINE = {"DCGM_FI_PROF_GR_ENGINE_ACTIVE", "DCGM_FI_PROF_GR_ENGINE_UTIL_RATIO"}
_LINE = re.compile(r"^(DCGM_\w+)\{(.*)\}\s+(\S+)")
_LABEL = re.compile(r'(\w+)="((?:[^"\\]|\\.)*)"')
_COMPUTE = re.compile(r"(\d+)g\.")


class Share(NamedTuple):
    """Part of one GPU: `size` is its part of the GPU, `busy` how much of that part works, in percent."""

    project: Optional[str]
    size: float
    busy: float


def compute_slices(gpu_type: str) -> int:
    return 4 if gpu_type.endswith("a30") else 7


def mig_share(profile: str, gpu_type: str) -> Optional[float]:
    """The part of a GPU's compute that a MIG profile such as "3g.40gb" takes."""
    found = _COMPUTE.search(profile or "")
    return int(found.group(1)) / compute_slices(gpu_type) if found else None


class _Gpu:
    def __init__(self):
        self.pods: set = set()  # (namespace, pod, virtual GPU) on the whole GPU
        self.instances: Dict[str, dict] = {}


def parse(text: str) -> Dict[str, _Gpu]:
    """{GPU UUID: what the exporter says about it}"""
    gpus: Dict[str, _Gpu] = {}
    for line in text.splitlines():
        found = _LINE.match(line)
        if not found:
            continue
        labels = {name.lower(): value for name, value in _LABEL.findall(found.group(2))}
        uuid = labels.get("uuid")
        if not uuid:
            continue
        gpu = gpus.setdefault(uuid, _Gpu())
        namespace = labels.get("namespace") or labels.get("pod_namespace")
        pod = (namespace, labels.get("pod") or labels.get("pod_name"), labels.get("vgpu")) if namespace else None
        instance_id = labels.get("gpu_i_id")
        if not instance_id:
            if pod:
                gpu.pods.add(pod)
            continue
        instance = gpu.instances.setdefault(
            instance_id, {"profile": labels.get("gpu_i_profile", ""), "pods": set(), "busy": None}
        )
        if pod:
            instance["pods"].add(pod)
        if found.group(1) in _ENGINE:
            try:
                value = float(found.group(3))
            except ValueError:
                continue
            if 0 <= value <= 1.001:  # not NaN, and not the exporter's "no value" numbers
                instance["busy"] = max(instance["busy"] or 0.0, min(value, 1.0) * 100)
    return gpus


def _split(pods: set, size: float, busy: float) -> List[Share]:
    """Pods that take turns on one GPU can't be told apart, so each counts for an equal part."""
    if not pods:
        return [Share(None, size, busy)]
    return [Share(namespace, size / len(pods), busy) for namespace, _, _ in sorted(pods, key=str)]


def shares_of(gpu: Optional[_Gpu], gpu_type: str, whole_gpu_busy: Optional[float]) -> Optional[List[Share]]:
    """
    Who holds which part of a GPU; the parts add up to the whole. None if its use can't be told.

    `whole_gpu_busy` is what NVML says, or None where it can't say.
    """
    if gpu is not None and gpu.instances:
        shares: List[Share] = []
        for instance in gpu.instances.values():
            size = mig_share(instance["profile"], gpu_type)
            if size is None or instance["busy"] is None:
                return None  # leaving out one part would make a GPU in use look idle
            shares += _split(instance["pods"], size, instance["busy"])
        rest = 1 - sum(share.size for share in shares)
        if rest < -0.001:
            return None
        return shares + ([Share(None, rest, 0.0)] if rest > 0.001 else [])
    if whole_gpu_busy is None:
        return None
    return _split(gpu.pods if gpu else set(), 1.0, whole_gpu_busy)


class DcgmSource:
    """The exporter's latest answer. One that is too old isn't used."""

    def __init__(self, url: str, http=None):
        self._url, self._http = url, http or requests.Session()
        self._gpus: Dict[str, _Gpu] = {}
        self._read_at: Optional[float] = None
        self._tried_at: Optional[float] = None
        self._failing = False

    def gpus(self, now: float) -> Dict[str, _Gpu]:
        if self._tried_at is None or now - self._tried_at >= READ_EVERY_SECONDS:
            self._tried_at = now
            try:
                answer = self._http.get(self._url, timeout=3)
                answer.raise_for_status()
                self._gpus, self._read_at, self._failing = parse(answer.text), now, False
            except requests.RequestException as exc:
                if not self._failing:  # told about once, not at every sample
                    self._failing = True
                    print(f"[heliox-agent] Can't read the DCGM exporter at {self._url}: {exc}", flush=True)
        fresh = self._read_at is not None and now - self._read_at <= FRESH_SECONDS
        return self._gpus if fresh else {}
