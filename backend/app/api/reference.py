"""
The API reference at /docs: the calls that a team API key can make, each with an example.

FastAPI's own pages load their scripts from another site, which our content policy blocks, so they stay blank.
This page needs no script. Its parameters and fields come from the code (OpenAPI), and tests/test_api_reference.py
sends every example to the app.
"""

import json
from functools import lru_cache
from html import escape
from typing import Any, Dict, List, NamedTuple, Optional
from urllib.parse import urlencode

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from app.core.config import get_settings

router = APIRouter(include_in_schema=False)

MONTH = {"start_date": "2026-12-01", "end_date": "2026-12-15"}
PERIOD = {"start": "2026-12-01", "end": "2026-12-15"}


class Example(NamedTuple):
    method: str
    path: str  # below /api/v1
    query: Dict[str, Any] = {}
    body: Optional[Dict[str, Any]] = None


SECTIONS: Dict[str, List[Example]] = {
    "Send data": [
        Example(
            "POST",
            "/ingest/usage",
            body={
                "metrics": [
                    {
                        "timestamp": "2026-12-10T09:00:00Z",
                        "provider": "aws",
                        "gpu_type": "a100",
                        "gpu_hours": 6,
                        "allocated_gpu_hours": 8,
                    }
                ]
            },
        ),
        Example(
            "POST",
            "/ingest/cost",
            body={"records": [{"date": "2026-12-10", "provider": "aws", "gpu_type": "a100", "cost_usd": 250.5}]},
        ),
        Example(
            "POST",
            "/ingest/jobs",
            body={
                "jobs": [
                    {
                        "job_id": "train-1042",
                        "model_name": "llama-70b",
                        "project": "search",
                        "provider": "aws",
                        "gpu_type": "a100",
                        "gpu_count": 8,
                        "status": "completed",
                        "start_time": "2026-12-10T09:00:00Z",
                        "end_time": "2026-12-10T17:00:00Z",
                    }
                ]
            },
        ),
    ],
    "Costs and usage": [
        Example("GET", "/costs/total", MONTH),
        Example("GET", "/costs/resources", MONTH),
        Example("GET", "/costs/", {**MONTH, "provider": "aws", "limit": 50}),
        Example("GET", "/usage/total", MONTH),
        Example("GET", "/analytics/cost/by-model", PERIOD),
        Example("GET", "/analytics/idle-waste", PERIOD),
        Example("GET", "/analytics/roi", PERIOD),
    ],
    "Savings and alerts": [
        Example("GET", "/recommendations/", {**MONTH, "min_savings": 10}),
        Example("GET", "/recommendations/savings"),
        Example("GET", "/anomalies", {"lookback_days": 14}),
        Example("GET", "/forecast/spend", {"horizon_days": 30, "allow_empty": "true"}),
    ],
    "Budgets": [
        Example("GET", "/budgets"),
        Example("POST", "/budgets", body={"environment": "prod", "monthly_budget_usd": 5000}),
        Example("GET", "/budgets/status"),
    ],
    "Bill reconciliation": [
        Example("GET", "/reconciliation", {"months": 3}),
        Example("PUT", "/reconciliation/invoices", body={"provider": "aws", "month": "2026-11", "amount_usd": 12480.2}),
    ],
    "Inference": [
        Example("GET", "/inference/models"),
        Example("GET", "/inference/summary", {"days": 7}),
    ],
}


def curl(example: Example, server: str) -> str:
    url = f"{server}{get_settings().API_V1_PREFIX}{example.path}"
    if example.query:
        url += "?" + urlencode(example.query)
    lines = [
        "curl" + ("" if example.method == "GET" else f" -X {example.method}") + f' "{url}"',
        '-H "X-API-Key: $HELIOX_API_KEY"',
    ]
    if example.body is not None:
        lines += ['-H "Content-Type: application/json"', f"-d '{json.dumps(example.body)}'"]
    return " \\\n  ".join(lines)


def _resolve(schema: Dict[str, Any], spec: Dict[str, Any]) -> Dict[str, Any]:
    while "$ref" in schema:
        schema = spec["components"]["schemas"][schema["$ref"].rsplit("/", 1)[-1]]
    return schema


def _type(schema: Dict[str, Any], spec: Dict[str, Any]) -> str:
    schema = _resolve(schema, spec)
    if "anyOf" in schema:
        kinds = [_type(option, spec) for option in schema["anyOf"]]
        # Decimals accept a number or its text; "null" only means that the field can be left out
        kinds = [kind for kind in kinds if kind != "null" and not (kind == "text" and "number" in kinds)]
        return " or ".join(dict.fromkeys(kinds))
    if "enum" in schema:
        return " or ".join(map(str, schema["enum"]))
    if schema.get("type") == "array":
        return f"list of {_type(schema['items'], spec)}"
    if schema.get("format") in ("date", "date-time"):
        return {"date": "date", "date-time": "date and time"}[schema["format"]]
    return {"string": "text", "boolean": "true or false"}.get(schema.get("type", ""), schema.get("type", "any"))


def _row(name: str, schema: Dict[str, Any], required: bool, text: Optional[str], spec: Dict[str, Any]) -> str:
    text = text or _resolve(schema, spec).get("description") or ""
    if not required:
        text = f"Optional. {text}"
    return f"<tr><td><code>{escape(name)}</code><td>{escape(_type(schema, spec))}<td>{escape(text.strip())}"


def _fields(schema: Dict[str, Any], spec: Dict[str, Any], prefix: str = "") -> List[str]:
    """The fields of a request body; those of a list's entries are named list[].field."""
    schema = _resolve(schema, spec)
    rows = []
    for name, field in schema.get("properties", {}).items():
        rows.append(_row(prefix + name, field, name in schema.get("required", []), field.get("description"), spec))
        if field.get("type") == "array" and "properties" in _resolve(field["items"], spec):
            rows += _fields(field["items"], spec, f"{prefix}{name}[].")
    return rows


def _call(example: Example, spec: Dict[str, Any], server: str) -> str:
    path = get_settings().API_V1_PREFIX + example.path
    operation = spec["paths"][path][example.method.lower()]
    rows = [
        _row(p["name"], p["schema"], p.get("required", False), p.get("description"), spec)
        for p in operation.get("parameters", [])
        if p["in"] == "query"
    ]
    if example.body is not None:
        rows += _fields(operation["requestBody"]["content"]["application/json"]["schema"], spec)
    table = f"<table><tr><th>Name<th>Type<th>Meaning{''.join(rows)}</table>" if rows else ""
    return (
        f"<h3>{escape(operation['summary'])}</h3>"
        f"<p><b>{example.method}</b> <code>{escape(path)}</code></p>{table}"
        f"<pre tabindex=0><code>{escape(curl(example, server))}</code></pre>"
    )


STYLE = """
:root{color-scheme:light dark}body{font:16px/1.6 system-ui,sans-serif;max-width:52rem;margin:0 auto;padding:2rem 1rem}
h2{margin-top:3rem}h3{margin:2.5rem 0 0}pre{overflow-x:auto;padding:1rem;border:1px solid #8885;border-radius:8px}
code{font:.875em ui-monospace,monospace}table{width:100%;border-collapse:collapse;font-size:.9rem}
th,td{text-align:left;vertical-align:top;padding:.4rem .75rem .4rem 0;border-bottom:1px solid #8885}
td{overflow-wrap:anywhere}nav a{margin-right:1rem}
"""


@lru_cache(maxsize=1)
def _page(app: Any, server: str) -> str:
    spec = app.openapi()
    ids = {title: title.lower().replace(" ", "-") for title in SECTIONS}
    links = "".join(f'<a href="#{anchor}">{escape(title)}</a>' for title, anchor in ids.items())
    sections = "".join(
        f'<h2 id="{ids[title]}">{escape(title)}</h2>' + "".join(_call(example, spec, server) for example in examples)
        for title, examples in SECTIONS.items()
    )
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width"><title>Heliox API reference</title><style>{STYLE}</style></head>
<body><h1>Heliox API reference</h1><nav>{links}</nav>
<h2 id="sign-in">API keys</h2>
<p>Send your team's key in the <code>X-API-Key</code> header. Create one in Heliox under Settings. An ingest-only key,
which every plan has, can only send data. Reading data needs a full-access key, which comes with a paid plan.</p>
<pre tabindex=0><code>export HELIOX_API_KEY=your-key</code></pre>
<h2 id="errors">Errors</h2>
<p>Go by the HTTP status. Most errors answer with this JSON. <code>error</code> can be a number or a short text, so
don't rely on it. Quote the <code>request_id</code> when you ask for help.</p>
<pre tabindex=0><code>{{"error": 403, "message": "...", "request_id": "..."}}</code></pre>
<table><tr><th>Status<th>Meaning
<tr><td>401<td>The key is missing, wrong or turned off.
<tr><td>402<td>Your plan doesn't include this feature.
<tr><td>403<td>The key or the plan doesn't allow this.
<tr><td>422<td>A value is missing or wrong. A list in <code>details</code> says which.
<tr><td>429<td>Too many requests. The <code>Retry-After</code> header says how many seconds to wait.</table>
{sections}
<p>The full description for tools: <a href="/openapi.json">openapi.json</a></p></body></html>"""


@router.get("/docs")
def reference(request: Request) -> HTMLResponse:
    return HTMLResponse(_page(request.app, get_settings().API_BASE_URL.rstrip("/")))


@router.get("/redoc")
def redoc() -> RedirectResponse:
    return RedirectResponse("/docs")
