## Heliox SDK (Python)

Minimal helper to send usage metrics.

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

Create the key under Settings. An ingest-only key is enough, and is on every plan.
