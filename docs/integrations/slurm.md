# Connect Slurm

A small script reads GPU jobs from Slurm's accounting (`sacct`) and sends them to Heliox, so spend is split by job name and
by account. It only reads. It needs Slurm accounting with GPUs recorded: `AccountingStorageTRES=gres/gpu` in `slurm.conf`.
Add types, such as `gres/gpu:h100`, to have them told apart.

1. In Heliox, create an **ingest-only API key**.
2. On a machine with `sacct`, as a user who may see everybody's jobs, copy the `agent` folder of the Heliox repository and run:

   ```bash
   pip install -r agent/requirements.txt
   HELIOX_API_KEY=... python agent/heliox_slurm.py --endpoint https://heliox.example.com --cluster hpc --provider aws
   ```

   `--provider` must be the cloud on your bill, or `on-prem`.
3. Keep it running as a service, or call it from cron with `--once`.

| If | Add |
|---|---|
| Slurm doesn't record the GPU type | `--gpu-type h100`, or `--partition-gpu gpu=h100` for each partition |
| Jobs share GPUs with `gres/shard` | `--shards-per-gpu 8` |
| Jobs run on MIG instances | Nothing: a type such as `a100_3g.40gb` counts as 3 of 7 slices |

It looks back two days each time. After a longer outage, start it once with `--days 30`. Sending a job twice is harmless.

To see how much of the GPUs sits idle, also run the Heliox agent on each GPU machine ([README](../../agent/README.md)).
