"""heliox inference — per-model inference cost and latency commands."""

from __future__ import annotations

from typing import Optional

import typer
from rich.console import Console

from heliox_cli.commands._common import connect
from heliox_cli.output import as_json, print_table

app = typer.Typer(help="Inspect per-model inference costs and latency.")
console = Console()

_OUTPUT_HELP = "Output format: table (default), json."


@app.command()
def models(
    output: str = typer.Option("table", "--output", "-o", help=_OUTPUT_HELP),
) -> None:
    """List tracked inference models with today's request count and avg cost/1k tokens."""
    with connect() as client:
        data = client.get_inference_models()

    if output == "json":
        as_json(data)
        return

    rows = []
    for m in data["models"]:
        avg_cost = m.get("avg_cost_per_1k_tokens")
        cost_str = f"${avg_cost:.4f}" if avg_cost is not None else "—"
        rows.append([
            m.get("model_name", ""),
            m.get("serving_framework", "custom"),
            m.get("cluster_name") or "—",
            str(m["total_requests_today"]),
            cost_str,
            m.get("last_seen", "")[:10] if m.get("last_seen") else "—",
        ])

    print_table(
        headers=["Model", "Framework", "Cluster", "Reqs Today", "$/1k Tokens", "Last Seen"],
        rows=rows,
        title="Inference Models",
    )


@app.command()
def summary(
    model: Optional[str] = typer.Option(None, "--model", "-m", help="Filter to a specific model."),
    days: int = typer.Option(7, "--days", "-d", help="Number of days to summarise."),
    output: str = typer.Option("table", "--output", "-o", help=_OUTPUT_HELP),
) -> None:
    """Show daily cost and request volume per model over the past N days."""
    with connect() as client:
        data = client.get_inference_summary(days=days, model_name=model)

    if output == "json":
        as_json(data)
        return

    rows = []
    for row in data["series"]:
        rows.append([
            row.get("date", ""),
            row.get("model_name", ""),
            str(row.get("request_count", 0)),
            f"${row['total_cost_usd'] or 0:.4f}",
            f"${row['avg_cost_per_request'] or 0:.6f}",
            f"{row['avg_duration_ms'] or 0:.0f} ms",
        ])

    print_table(
        headers=["Date", "Model", "Requests", "Total Cost", "Avg/Req", "Avg Latency"],
        rows=rows,
        title=f"Inference Cost Summary — last {days} days",
    )


@app.command()
def top(
    days: int = typer.Option(7, "--days", "-d", help="Number of days to consider."),
    limit: int = typer.Option(10, "--limit", "-n", help="Number of models to show."),
    output: str = typer.Option("table", "--output", "-o", help=_OUTPUT_HELP),
) -> None:
    """Show the most expensive inference models by total cost."""
    with connect() as client:
        data = client.get_inference_top(days=days)

    if output == "json":
        as_json(data)
        return

    rows = []
    for i, m in enumerate(data["models"][:limit], 1):
        avg_cost = m.get("avg_cost_per_1k_tokens")
        cost_str = f"${avg_cost:.4f}" if avg_cost is not None else "—"
        rows.append([
            str(i),
            m.get("model_name", ""),
            f"${m.get('total_cost_usd', 0):.4f}",
            str(m.get("total_requests", 0)),
            cost_str,
            "—" if m["p99_cost_per_request"] is None else f"${m['p99_cost_per_request']:.6f}",
        ])

    print_table(
        headers=["#", "Model", "Total Cost", "Requests", "$/1k Tokens", "p99 Cost/Req"],
        rows=rows,
        title=f"Top Inference Models by Cost — last {days} days",
    )
