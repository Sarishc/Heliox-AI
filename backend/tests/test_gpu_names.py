"""One GPU, one name: what bills, drivers and people call it must meet in the same place."""

import pytest

from app.core.gpu_names import aws_instance_gpu, azure_meter_gpu, canonical_gpu, gcp_sku_gpu, is_gpu


@pytest.mark.parametrize(
    "name, expected",
    [
        ("H100", "h100"),
        (" a100 ", "a100"),
        ("NVIDIA H100 80GB HBM3", "h100"),
        ("NVIDIA A100-SXM4-80GB", "a100"),
        ("nvidia-a10g", "a10g"),
        ("Tesla T4", "t4"),
        ("p5.48xlarge", "h100"),
        ("ml.p4d.24xlarge", "a100"),
        ("p6-b200.48xlarge", "b200"),
        ("NVIDIA GeForce RTX 4090", "rtx-4090"),
        ("Nvidia Tesla A100 GPU running in Iowa", "a100"),
        ("m5.large", "m5.large"),
        ("compute-engine", "compute-engine"),
        ("my-own-accelerator", "my-own-accelerator"),
        (None, ""),
    ],
)
def test_canonical_gpu(name, expected):
    assert canonical_gpu(name) == expected
    assert canonical_gpu(expected) == expected  # stored names keep their meaning


def test_what_counts_as_a_gpu():
    assert all(map(is_gpu, ("a100", "g5.xlarge", "mock-gpu", "RTX 4090")))
    assert not any(map(is_gpu, ("ec2", "azure_vm", "unknown", "m5.large", "", None)))


def test_aws_instance_types():
    assert aws_instance_gpu("g4dn.xlarge") == "t4"
    assert aws_instance_gpu("p5en.48xlarge") == "h200"
    assert aws_instance_gpu("m7i.4xlarge") is None
    assert aws_instance_gpu("NoInstanceType") is None


@pytest.mark.parametrize(
    "sku, expected",
    [
        ("Nvidia Tesla T4 GPU attached to Spot Preemptible VMs running in Iowa", "t4"),
        ("Nvidia H100 80GB GPU running in Americas", "h100"),
        ("A3 Instance Core running in Americas", "h100"),
        ("N2 Instance Core running in Americas", None),
        ("SSD backed PD Capacity", None),
        (None, None),
    ],
)
def test_gcp_skus(sku, expected):
    assert gcp_sku_gpu(sku) == expected


@pytest.mark.parametrize(
    "meter, expected",
    [
        ("NCadsA100v4 Series", "a100"),
        ("Virtual Machines NCads H100 v5 Series", "h100"),
        ("NCasT4_v3 Series", "t4"),
        ("NCSv3 Series", "v100"),
        ("NVadsA10v5 Series", "a10"),
        ("Dv3/DSv3 Series", None),
        ("", None),
    ],
)
def test_azure_meters(meter, expected):
    assert azure_meter_gpu(meter) == expected
