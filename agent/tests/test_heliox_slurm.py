"""Slurm: what sacct prints becomes jobs that Heliox can price."""

import os
import stat
import sys
from pathlib import Path

import pytest
import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import heliox_slurm as slurm  # noqa: E402
from heliox_agent import AgentError  # noqa: E402

T0, T1 = 1766700000, 1766707200
SACCT = f"""\
101|train-llm|nlp|gpu|COMPLETED|{T0}|{T1}|billing=64,cpu=64,gres/gpu:h100=8,gres/gpu=8,mem=512G,node=1
102|a|b|c|nlp|gpu|RUNNING|{T0}|Unknown|cpu=8,gres/gpu:h100=1,gres/gpu=1,mem=64G,node=1
103|sweep|vision|gpu|CANCELLED by 1001|{T0}|{T1}|cpu=8,gres/gpu=2,node=1
104|cpu-only|nlp|cpu|COMPLETED|{T0}|{T1}|cpu=64,mem=512G,node=1
105|waiting|nlp|gpu|PENDING|Unknown|Unknown|cpu=8,gres/gpu=2
106|slice|vision|mig|TIMEOUT|{T0}|{T1}|cpu=8,gres/gpu:a100_3g.20gb=1,gres/gpu=1
107|shard|vision|shared|OUT_OF_MEMORY|{T0}|{T1}|cpu=8,gres/shard=10
108|mixed||gpu|NODE_FAIL|{T0}|{T1}|gres/gpu:h100=2,gres/gpu:l40s=4,gres/gpu=6
109|never-ran|nlp|gpu|CANCELLED by 0|None|{T1}|
"""


def _args(*more):
    return slurm.parse_args(["--endpoint", "http://x", "--cluster", "HPC One", *more])


def _jobs(*more):
    jobs, unknown = slurm.jobs_from(SACCT, _args(*more))
    return {job["job_id"]: job for job in jobs}, unknown


def test_reads_jobs():
    jobs, unknown = _jobs("--gpu-type", "a100", "--shards-per-gpu", "8", "--provider", "aws")
    assert jobs["HPC-One/101"] == {
        "job_id": "HPC-One/101",
        "model_name": "train-llm",
        "provider": "aws",
        "gpu_type": "h100",
        "gpu_count": 8,
        "status": "completed",
        "start_time": "2025-12-25T22:00:00+00:00",
        "end_time": "2025-12-26T00:00:00+00:00",
        "project": "nlp",
    }
    running = jobs["HPC-One/102"]
    assert (running["model_name"], running["status"], "end_time" in running) == ("a|b|c", "running", False)
    found = {i.split("/", 1)[1]: (j["gpu_type"], j["gpu_count"], j.get("gpu_share"), j["status"]) for i, j in jobs.items()}
    assert found["103"] == ("a100", 2, None, "cancelled")
    assert found["106"] == ("a100", 1, 3 / 7, "failed")
    assert found["107"] == ("a100", 2, 0.625, "failed")  # 10 of 8 shards a GPU: 1.25 GPUs
    assert found["108/h100"][:2] == ("h100", 2) and found["108/l40s"][:2] == ("l40s", 4)
    assert len(jobs) == 7 and unknown == 0


def test_says_when_the_gpu_type_is_not_known():
    jobs, unknown = _jobs()
    assert unknown == 1 and "HPC-One/103" not in jobs
    assert _jobs("--partition-gpu", "gpu=l4")[0]["HPC-One/103"]["gpu_type"] == "l4"


class Heliox:
    def __init__(self, *answers):
        self.answers, self.sent = list(answers), []

    def post(self, url, json, headers, timeout):
        answer = self.answers.pop(0) if self.answers else 200
        if isinstance(answer, Exception):
            raise answer
        self.sent.append([job["job_id"] for job in json["jobs"]])
        return type("Answer", (), {"status_code": answer, "text": ""})()


def test_sends_only_what_changed_and_again_after_a_failure():
    jobs = [{"job_id": "a", "status": "running"}, {"job_id": "b", "status": "running"}]
    heliox = Heliox(requests.ConnectionError("down"), 503)
    reporter = slurm.Reporter(heliox, "http://x/", "key")
    assert reporter.send(jobs) == (0, False)
    assert reporter.send(jobs) == (0, False)
    assert reporter.send(jobs) == (2, True)
    assert reporter.send(jobs) == (0, True)
    assert reporter.send([jobs[0], {"job_id": "b", "status": "completed"}]) == (1, True)
    assert heliox.sent[-1] == ["b"]


def test_runs_sacct_with_times_that_need_no_time_zone(tmp_path, monkeypatch):
    fake = tmp_path / "sacct"
    fake.write_text('#!/bin/sh\necho "$SLURM_TIME_FORMAT $*"\n')
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")
    out = slurm.read_sacct(2)
    assert out.startswith("%s --allusers") and "--starttime=now-2days" in out
    fake.write_text("#!/bin/sh\necho no accounting >&2\nexit 1\n")
    with pytest.raises(AgentError, match="no accounting"):
        slurm.read_sacct(2)
