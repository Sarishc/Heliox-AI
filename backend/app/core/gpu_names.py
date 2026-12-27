"""One name per GPU type, whatever the source calls it.

A bill names a machine ("p5.48xlarge", "Nvidia Tesla A100 GPU running in Iowa", "NDasrA100v4 Series"),
the agent names a card ("NVIDIA A10G"), and people type what they like. Idle waste and cost per model
match spend with usage and jobs on the GPU type, so all of them are read through `canonical_gpu`.

What isn't recognised keeps its own name, in lower case and trimmed.
"""

import re
from functools import lru_cache
from typing import Optional

# Longer names first where one starts with another
_CARDS = (
    "gb300 gb200 gh200 b300 b200 h200 h800 h100 a800 a100 v100 p100 l40s l40 a10g a10 a16 a40 a30 "
    "l4 t4g t4 p40 p4 k80 m60 mi355x mi350x mi325x mi300x mi300a mi250x mi250 mi210 mi100 mi25"
).split()
_CARD_SET = frozenset(_CARDS)
_VENDOR_WORDS = frozenset({"nvidia", "tesla", "geforce", "quadro", "amd", "instinct", "radeon"})

# AWS instance families with GPUs. Checked against the EC2 accelerated computing instance types page
_AWS_FAMILIES = {
    "p2": "k80",
    "p3": "v100",
    "p3dn": "v100",
    "p4d": "a100",
    "p4de": "a100",
    "p5": "h100",
    "p5e": "h200",
    "p5en": "h200",
    "p6-b200": "b200",
    "p6-b300": "b300",
    "p6e-gb200": "gb200",
    "g3": "m60",
    "g3s": "m60",
    "g4dn": "t4",
    "g5": "a10g",
    "g5g": "t4g",
    "g6": "l4",
    "g6f": "l4",
    "gr6": "l4",
    "gr6f": "l4",
    "g6e": "l40s",
    "g7e": "rtx-pro-6000-blackwell-server-edition",  # as its driver names the card
}
_AWS_INSTANCE = re.compile(r"^(?:ml\.)?([a-z0-9]+(?:-[a-z]+\d+)?)\.(?:\d*x?large|metal|medium|small|micro)[\w-]*$")

# Google's accelerator machines bill their CPUs and memory on lines that name only the machine
_GCP_MACHINES = (
    ("a3 ultra", "h200"),
    ("a3 high", "h100"),
    ("a3 mega", "h100"),
    ("a3 instance", "h100"),
    ("a3plus", "h100"),
    ("a2 instance", "a100"),
    ("a2 ultra", "a100"),
    ("g2 instance", "l4"),
    ("a4 instance", "b200"),
)

# Azure GPU series whose name leaves the card out
_AZURE_SERIES = (
    (re.compile(r"\bncas\w*t4|\bnc\w*_?t4", re.I), "t4"),
    (re.compile(r"\bnc\w*v3\b|\bnds?v2\b|\bnd\w*_v2\b", re.I), "v100"),
    (re.compile(r"\bnc\w*v2\b", re.I), "p100"),
    (re.compile(r"\bnd\w*asr\w*v4\b", re.I), "a100"),
)

# What the connectors call spend on something other than a GPU machine, or not known to be on one
NOT_GPU = frozenset(
    "ec2 sagemaker compute-engine vertex-ai gke azure_vm azure_ml azure_aks azure_batch azure_other compute other unknown".split()
)


@lru_cache(maxsize=4096)
def canonical_gpu(name: Optional[str]) -> str:
    text = (name or "").lower().strip()
    if not text or text in _CARD_SET or text in NOT_GPU:
        return text
    instance = _AWS_INSTANCE.match(text)
    if instance:
        return _AWS_FAMILIES.get(instance.group(1), text)
    words = re.split(r"[^a-z0-9]+", text)
    for word in words:
        if word in _CARD_SET:
            return word
    if _VENDOR_WORDS.isdisjoint(words):
        return text
    return "-".join(word for word in words if word and word not in _VENDOR_WORDS) or text


def is_gpu(gpu_type: Optional[str]) -> bool:
    """Whether spend under this name is known to be on GPUs: anything but a connector's catch-all buckets."""
    name = canonical_gpu(gpu_type)
    # An AWS instance type that kept its name has no GPU we know of
    return bool(name) and name not in NOT_GPU and not _AWS_INSTANCE.match(name)


# "t4g.2xlarge" is a machine with only CPUs that shares its name with a card
_SIZE = r"\.(?:\d*x?large|metal|medium|small|micro|nano)\b"
_CARD = re.compile(rf"(?<![a-z0-9])(?:\d+x)?(?:hgx|dgx)?-?({'|'.join(_CARDS)})(?:ib)?(?![a-z0-9]|{_SIZE})", re.I)


def card_in(text: Optional[str]) -> Optional[str]:
    """The GPU named anywhere in a text such as "gd-8xh100ib-i128" or "NVIDIA H200 NVLink", or None."""
    found = _CARD.search(text or "")
    return found.group(1).lower() if found else None


def aws_instance_gpu(instance_type: Optional[str]) -> Optional[str]:
    """The GPU in an EC2 or SageMaker instance type, or None if it has none we know."""
    match = _AWS_INSTANCE.match((instance_type or "").lower().strip())
    return _AWS_FAMILIES.get(match.group(1)) if match else None


def gcp_sku_gpu(sku: Optional[str]) -> Optional[str]:
    """The GPU a Google Cloud SKU description pays for, or None."""
    text = (sku or "").lower()
    if "gpu" in text:
        for word in re.split(r"[^a-z0-9]+", text):
            if word in _CARD_SET:
                return word
    return next((gpu for machine, gpu in _GCP_MACHINES if machine in text), None)


def azure_meter_gpu(meter_subcategory: Optional[str]) -> Optional[str]:
    """The GPU in an Azure meter subcategory such as "Virtual Machines NCadsA100v4 Series", or None."""
    text = meter_subcategory or ""
    if not re.search(r"\bN[CDGV]", text, re.I):  # GPU machines are the N series
        return None
    # The card can run into the words around it: "NCadsA100v4", "NVadsA10v5", "NCads H100 v5"
    card = re.search(r"GB300|GB200|H200|H100|A100|A10|T4|V100|MI300X", text, re.I)
    if card:
        return card.group(0).lower()
    return next((gpu for series, gpu in _AZURE_SERIES if series.search(text)), None)
