"""GPUs that are split between pods: every part is counted once, and nothing unknown is called idle."""

import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest
import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import dcgm  # noqa: E402
import heliox_agent as agent  # noqa: E402
from dcgm import Share  # noqa: E402

# As the exporter writes it: 4.2 with MIG, and a newer release with renamed metrics
MIG = """# HELP DCGM_FI_PROF_GR_ENGINE_ACTIVE Ratio of time the graphics engine is active.
# TYPE DCGM_FI_PROF_GR_ENGINE_ACTIVE gauge
DCGM_FI_DEV_FB_USED{gpu="0",UUID="GPU-a",modelName="NVIDIA A100-SXM4-40GB",GPU_I_PROFILE="1g.5gb",GPU_I_ID="9",Hostname="n1"} 12
DCGM_FI_PROF_GR_ENGINE_ACTIVE{gpu="0",UUID="GPU-a",device="nvidia0",modelName="NVIDIA A100-SXM4-40GB",GPU_I_PROFILE="3g.20gb",GPU_I_ID="1",Hostname="n1",container="c",namespace="search",pod="s-0"} 0.500000
DCGM_FI_PROF_GR_ENGINE_ACTIVE{gpu="0",UUID="GPU-a",device="nvidia0",modelName="NVIDIA A100-SXM4-40GB",GPU_I_PROFILE="2g.10gb",GPU_I_ID="3",Hostname="n1",container="c",namespace="chat",pod="c-0"} 1.000000
DCGM_FI_PROF_GR_ENGINE_ACTIVE{gpu="0",UUID="GPU-a",device="nvidia0",modelName="NVIDIA A100-SXM4-40GB",GPU_I_PROFILE="1g.5gb",GPU_I_ID="9",Hostname="n1"} 0.000000
"""
SLICED = """DCGM_FI_DEV_GPU_UTIL_RATIO{gpu="1",uuid="GPU-b",pod_name="a",pod_namespace="search",vgpu="0"} 0.4
DCGM_FI_DEV_GPU_UTIL_RATIO{gpu="1",uuid="GPU-b",pod_name="a",pod_namespace="search",vgpu="1"} 0.4
DCGM_FI_DEV_GPU_UTIL_RATIO{gpu="1",uuid="GPU-b",pod_name="b",pod_namespace="chat",vgpu="2"} 0.4
DCGM_FI_DEV_GPU_TEMP{gpu="1",uuid="GPU-b",pod_name="b",pod_namespace="chat",vgpu="2"} 60
"""


class Exporter:
    def __init__(self, *answers):
        self.answers = list(answers)

    def get(self, url, timeout):
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, Exception):
            raise answer
        return type("Answer", (), {"text": answer, "raise_for_status": lambda self: None})()


class Nvml:
    """Two GPUs. The first is split with MIG, so NVML refuses its utilization."""

    class NVMLError(Exception):
        pass

    def nvmlDeviceGetCount(self):
        return 2

    def nvmlDeviceGetHandleByIndex(self, i):
        return i

    def nvmlDeviceGetName(self, handle):
        return "NVIDIA A100-SXM4-40GB"

    def nvmlDeviceGetUUID(self, handle):
        return b"GPU-a" if handle == 0 else "GPU-b"

    def nvmlDeviceGetUtilizationRates(self, handle):
        if handle == 0:
            raise self.NVMLError("Not Supported")
        return type("Rates", (), {"gpu": 40})()


def _total(shares):
    return round(sum(s.size for s in shares), 9)


@pytest.mark.parametrize("metric", ["DCGM_FI_PROF_GR_ENGINE_ACTIVE", "DCGM_FI_PROF_GR_ENGINE_UTIL_RATIO"])
def test_mig_parts_add_up_to_the_whole_gpu(metric):
    gpu = dcgm.parse(MIG.replace("DCGM_FI_PROF_GR_ENGINE_ACTIVE", metric))["GPU-a"]
    shares = dcgm.shares_of(gpu, "a100", None)
    assert Share("search", 3 / 7, 50.0) in shares and Share("chat", 2 / 7, 100.0) in shares
    assert Share(None, 1 / 7, 0.0) in shares and _total(shares) == 1  # the free instance and the slice left over


@pytest.mark.parametrize("value", [None, "NaN", "9223372036854775794"])
def test_a_part_that_cannot_be_read_leaves_the_gpu_out(value):
    line = [x for x in MIG.splitlines() if x.startswith("DCGM_FI_PROF") and 'GPU_I_ID="9"' in x][0]
    text = MIG.replace(line, "" if value is None else line.replace("0.000000", value))
    assert dcgm.shares_of(dcgm.parse(text)["GPU-a"], "a100", None) is None


def test_pods_that_take_turns_count_equally():
    shares = dcgm.shares_of(dcgm.parse(SLICED)["GPU-b"], "a100", 40.0)
    assert [(s.project, round(s.size, 3), s.busy) for s in shares] == [
        ("chat", 0.333, 40.0),
        ("search", 0.333, 40.0),
        ("search", 0.333, 40.0),
    ]


def test_sizes_of_mig_profiles():
    assert dcgm.mig_share("1g.10gb+me", "h100") == 1 / 7
    assert dcgm.mig_share("1c.3g.40gb", "a100") == 3 / 7
    assert dcgm.mig_share("2g.12gb", "nvidia-a30") == 0.5
    assert dcgm.mig_share("", "a100") is None


def test_hours_go_to_the_namespaces_and_add_up(monkeypatch):
    reader = agent.NvmlReader(Nvml(), dcgm.DcgmSource("http://x", Exporter(MIG + SLICED)))
    samples = reader.read()
    assert [s["utilization"] for s in samples] == [100.0, 40.0]  # the busiest part, for the idle clock
    acc = agent.IntervalAccumulator()
    acc.add(samples)
    acc.add(samples)
    hours = acc.flush(3600 * 21)
    assert round(sum(h["allocated_gpu_hours"] for h in hours), 3) == 42  # two GPUs, 21 hours
    held = {(h.get("project"), h["allocated_gpu_hours"], h["gpu_hours"]) for h in hours}
    assert ("search", 9.0, 4.5) in held and ("chat", 6.0, 6.0) in held and (None, 6.0, 0.0) in held
    assert ("search", 14.0, 5.6) in held and ("chat", 7.0, 2.8) in held
    now = datetime.now(timezone.utc)
    sent = agent.build_usage_payload(hours, "aws", {"environment": "prod"}, now)["metrics"]
    assert {m["tags"].get("project") for m in sent} == {"search", "chat", None}
    sent = agent.build_usage_payload(hours, "aws", {"project": "mine"}, now)["metrics"]
    assert {m["tags"]["project"] for m in sent} == {"mine"}


def test_a_little_work_on_a_small_part_is_not_idle():
    text = MIG.replace("0.500000", "0").replace("1.000000", "0.05")
    reader = agent.NvmlReader(Nvml(), dcgm.DcgmSource("http://x", Exporter(text)))
    clock = agent.IdleClock(2, now=0)
    reader._nvml.nvmlDeviceGetUtilizationRates = Nvml().nvmlDeviceGetUtilizationRates
    clock.add([{**s, "utilization": 0.0} if s["index"] == 1 else s for s in reader.read()], now=100)
    assert clock.idle_for(100) == 0


def test_an_exporter_that_stops_answering_never_means_idle(capsys):
    source = dcgm.DcgmSource("http://x", Exporter(MIG, requests.ConnectionError("down")))
    assert source.gpus(0) and source.gpus(16) and source.gpus(60)
    assert source.gpus(61) == {} and source.gpus(200) == {}
    assert capsys.readouterr().out.count("Can't read") == 1
