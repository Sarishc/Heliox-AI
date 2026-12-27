#!/usr/bin/env python3
"""Heliox for Slurm: report GPU jobs from Slurm's accounting, so that spend is split by job name and account.

Run it on one machine that has the `sacct` command, as a user who may see everybody's jobs:

    HELIOX_API_KEY=... python heliox_slurm.py --endpoint https://heliox.example.com --cluster hpc --provider on-prem

It reads with `sacct` only and never changes a job. Sending a job again updates it, so restarts are harmless.
"""

import argparse
import math
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple

import requests

from dcgm import mig_share
from heliox_agent import AgentError, install_signal_handlers, load_api_key

FIELDS = ("JobIDRaw", "JobName", "Account", "Partition", "State", "Start", "End", "AllocTRES")
BATCH = 500
_ID_PART = re.compile(r"[^A-Za-z0-9._:-]+")
_MIG_TYPE = re.compile(r"(?:(?P<card>[a-z0-9]+)[_-])?(?P<profile>\d+g\.\d+gb\S*)$")
_STATES = {
    "COMPLETED": "completed",
    "CANCELLED": "cancelled",
    "RUNNING": "running",
    "SUSPENDED": "running",
    "COMPLETING": "running",
    "RESIZING": "running",
}


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Report Slurm GPU jobs to Heliox", allow_abbrev=False)
    parser.add_argument("--endpoint", required=True, help="Heliox API base URL")
    parser.add_argument("--api-key-file", help="File with the team API key (default: the HELIOX_API_KEY env var)")
    parser.add_argument("--cluster", required=True, help="A name for this Slurm cluster")
    parser.add_argument("--provider", default="on-prem", help="The cloud it runs on, as on your bill (default on-prem)")
    parser.add_argument("--gpu-type", help="GPU of jobs whose GPU type Slurm doesn't record, e.g. h100")
    parser.add_argument(
        "--partition-gpu", action="append", default=[], metavar="PARTITION=GPU", help="The same for one partition"
    )
    parser.add_argument("--shards-per-gpu", type=int, help="If you share GPUs with gres/shard: shards of one GPU")
    parser.add_argument("--environment", help="Environment tag (prod/staging/dev)")
    parser.add_argument("--interval", type=int, default=300, help="Seconds between reports (default 300)")
    parser.add_argument("--days", type=int, default=2, help="How far back to look for jobs (default 2)")
    parser.add_argument("--once", action="store_true", help="Report once and exit, e.g. from cron")
    args = parser.parse_args(argv)
    if not all(re.fullmatch(r"[^=]+=[^=]+", item) for item in args.partition_gpu):
        parser.error("--partition-gpu must look like PARTITION=GPU")
    if args.shards_per_gpu is not None and args.shards_per_gpu < 1:
        parser.error("--shards-per-gpu must be at least 1")
    args.partitions = dict(item.split("=") for item in args.partition_gpu)
    return args


def read_sacct(days: int) -> str:
    command = ["sacct", "--allusers", "--allocations", "--noheader", "--parsable2"]
    command += [f"--starttime=now-{days}days", "--endtime=now", f"--format={','.join(FIELDS)}"]
    try:
        # %s: seconds since 1970, so that the machine's time zone doesn't matter
        env = {**os.environ, "SLURM_TIME_FORMAT": "%s"}
        done = subprocess.run(command, capture_output=True, text=True, timeout=120, env=env)
    except FileNotFoundError as exc:
        raise AgentError("The sacct command isn't installed here. Run this on a Slurm login or controller node") from exc
    except subprocess.TimeoutExpired as exc:
        raise AgentError("sacct didn't answer within two minutes") from exc
    if done.returncode != 0:
        raise AgentError(f"sacct failed: {done.stderr.strip()[:300]}")
    return done.stdout


def gpus_of(tres: str, partition: str, args: argparse.Namespace) -> List[Tuple[Optional[str], int, Optional[float]]]:
    """[(GPU type, count, part of each GPU)] from AllocTRES such as "cpu=8,gres/gpu:h100=4,gres/gpu=4,node=1"."""
    default = args.partitions.get(partition) or args.gpu_type
    typed: List[Tuple[Optional[str], int, Optional[float]]] = []
    untyped = shards = 0
    for item in tres.lower().split(","):
        name, _, number = item.partition("=")
        if not number.isdigit() or int(number) == 0:
            continue
        kind, _, gpu = name.partition(":")
        if kind == "gres/gpu" and gpu:
            mig = _MIG_TYPE.search(gpu)
            card = (mig.group("card") or default) if mig else gpu
            typed.append((card, int(number), mig_share(mig.group("profile"), card or "") if mig else None))
        elif kind == "gres/gpu":
            untyped = int(number)
        elif kind == "gres/shard" and not gpu:
            shards = int(number)
    if typed:  # "gres/gpu" then repeats their sum
        return typed
    if untyped:
        return [(default, untyped, None)]
    if shards and args.shards_per_gpu:
        gpus = shards / args.shards_per_gpu
        count = math.ceil(gpus)
        return [(default, count, None if gpus == count else round(gpus / count, 6))]
    return []


def _time(value: str) -> Optional[str]:
    return datetime.fromtimestamp(int(value), timezone.utc).isoformat() if value.isdigit() else None


def jobs_from(output: str, args: argparse.Namespace) -> Tuple[List[Dict], int]:
    """The GPU jobs in sacct's output, and how many had to be left out because their GPU type isn't known."""
    jobs, unknown = [], 0
    cluster = _ID_PART.sub("-", args.cluster).strip("-.:_") or "slurm"
    for line in output.splitlines():
        parts = line.split("|")
        if len(parts) < len(FIELDS):
            continue
        # A job name may contain the separator; the other fields can't
        values = [parts[0], "|".join(parts[1 : len(parts) - 6]), *parts[-6:]]
        job_id, name, account, partition, state, start, end, tres = (v.strip() for v in values)
        started = _time(start)
        if started is None:
            continue  # not started yet
        gpus = gpus_of(tres, partition, args)
        status = _STATES.get(state.split(" ")[0].rstrip("+"), "failed")
        for gpu_type, count, share in gpus:
            if not gpu_type:
                unknown += 1
                continue
            job = {
                "job_id": f"{cluster[:40]}/{job_id}" + (f"/{_ID_PART.sub('-', gpu_type)[:30]}" if len(gpus) > 1 else ""),
                "model_name": name[:255] or "Slurm job",
                "provider": args.provider,
                "gpu_type": gpu_type[:100],
                "gpu_count": count,
                "status": status,
                "start_time": started,
            }
            ended = _time(end)
            if ended and status != "running":
                job["end_time"] = ended
            if share is not None:
                job["gpu_share"] = share
            if account:
                job["project"] = account[:120]
            if args.environment:
                job["environment"] = args.environment
            jobs.append(job)
    return jobs, unknown


class Reporter:
    def __init__(self, http, endpoint: str, api_key: str):
        self._http, self._url = http, f"{endpoint.rstrip('/')}/api/v1/ingest/jobs"
        self._headers = {"X-API-Key": api_key}
        self._sent: Dict[str, Dict] = {}  # what Heliox has already

    def send(self, jobs: List[Dict]) -> Tuple[int, bool]:
        """Send what is new or changed. Returns how many arrived and whether that is all of them."""
        changed = [job for job in jobs if self._sent.get(job["job_id"]) != job]
        arrived, complete = 0, True
        for at in range(0, len(changed), BATCH):
            batch = changed[at : at + BATCH]
            try:
                answer = self._http.post(self._url, json={"jobs": batch}, headers=self._headers, timeout=30)
            except requests.RequestException as exc:
                print(f"[heliox-slurm] Could not reach Heliox, will try again: {exc}", flush=True)
                return arrived, False
            if answer.status_code >= 400:
                print(f"[heliox-slurm] Rejected: HTTP {answer.status_code}: {answer.text[:500]}", flush=True)
                complete = False
                if answer.status_code != 422:
                    break
                continue
            arrived += len(batch)
            self._sent.update({job["job_id"]: job for job in batch})
        current = {job["job_id"] for job in jobs}
        self._sent = {job_id: job for job_id, job in self._sent.items() if job_id in current}
        return arrived, complete


def main() -> None:
    install_signal_handlers()
    args = parse_args()
    try:
        reporter = Reporter(requests.Session(), args.endpoint, load_api_key(dict(os.environ), args.api_key_file))
        while True:
            complete = False
            try:
                jobs, unknown = jobs_from(read_sacct(args.days), args)
                arrived, complete = reporter.send(jobs)
                print(f"[heliox-slurm] {len(jobs)} GPU jobs, sent {arrived} new or changed", flush=True)
                if unknown:
                    print(
                        f"[heliox-slurm] Left out {unknown} jobs whose GPU type Slurm doesn't record. "
                        "Name it with --gpu-type or --partition-gpu.",
                        flush=True,
                    )
            except AgentError as exc:
                if args.once:
                    raise
                print(f"[heliox-slurm] {exc}. Will try again", flush=True)
            if args.once:
                sys.exit(0 if complete else 1)
            time.sleep(args.interval)
    except AgentError as exc:
        print(f"[heliox-slurm] ERROR: {exc}", file=sys.stderr, flush=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
