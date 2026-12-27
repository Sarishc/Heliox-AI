# Kubernetes and shared GPUs

The Heliox agent measures how busy each GPU is. Install it with the Helm chart (`charts/heliox`, `agent.*` values).

If several pods share a GPU, through MIG or time slicing, also let the agent read NVIDIA's
[DCGM exporter](https://github.com/NVIDIA/dcgm-exporter), which the NVIDIA GPU Operator installs. Heliox then:

- measures GPUs that are split with **MIG**, which can't be measured otherwise;
- splits each GPU's hours between the **namespaces** that hold it. They appear as projects on the overview, for spend
  that no reported job explains.

```yaml
agent:
  dcgmUrl: "http://$(NODE_IP):9400/metrics"
```

The exporter must be reachable on the node's own address: give its pods `hostPort: 9400`, or run it with host networking.

## How shares are counted

| Setup | Counted as |
|---|---|
| MIG | Each instance's part of the GPU's compute: `3g.40gb` is 3 of 7 slices. Slices that nobody uses count as idle. |
| Time slicing, MPS | Equal parts for the pods on the GPU: NVIDIA doesn't report how much each one uses. |
| One pod per GPU | The whole GPU. |

- **MIG** needs an exporter that reports `DCGM_FI_PROF_GR_ENGINE_ACTIVE` or, in newer releases,
  `DCGM_FI_PROF_GR_ENGINE_UTIL_RATIO`. Older releases have it turned off in their list of metrics. Without it, these GPUs
  are left out rather than shown as idle.
- **Time slicing** needs the exporter's option `--kubernetes-virtual-gpus`. Without it, the exporter names only one of the
  pods, and Heliox gives that one the whole GPU.
- If you start the agent with `--project`, that project is used instead of the namespaces.

If your scheduler reports jobs to Heliox, set `gpu_share` on jobs that hold part of a GPU: `0.5` is half.
