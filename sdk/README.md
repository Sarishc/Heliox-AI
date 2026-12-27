## Heliox SDK (Python)

Minimal helper to send usage metrics and jobs.

### Install
```
pip install -r sdk/requirements.txt
```

### Example
```python
from sdk.heliox_sdk import send_usage, build_metric

metrics = [
    build_metric(provider="aws", gpu_type="a100", gpu_hours=1.5, tags={"env":"prod"})
]
send_usage(endpoint="https://heliox.your-company.com", api_key="YOUR_API_KEY", metrics=metrics)
```

### Jobs
Jobs let Heliox split spend by model and project. Call this when a job starts, and again with the same
`job_id` and an `end_time` when it ends.
```python
from sdk.heliox_sdk import send_jobs

send_jobs(endpoint="https://heliox.your-company.com", api_key="YOUR_API_KEY", jobs=[{
    "job_id": "train-1042", "model_name": "llama-70b", "project": "search", "provider": "aws",
    "gpu_type": "h100", "gpu_count": 8, "status": "running", "start_time": "2026-12-10T09:00:00Z",
}])
```

Create the key under Settings. An ingest-only key is enough, and is on every plan.
