"""heliox anomalies — list."""

from __future__ import annotations

import typer
from rich.console import Console

from heliox_cli.commands._common import connect, print_csv
from heliox_cli.output import as_json, print_table

app = typer.Typer(help="View detected cost anomalies.")
console = Console()

_FIELDS = ["date", "severity", "provider", "gpu_type", "message"]
_COLOURS = {"high": "bold red", "medium": "yellow"}


@app.callback()
def main() -> None:
    """View detected cost anomalies."""  # keeps `list` a subcommand while it is the only one


@app.command(name="list")
def list_anomalies(
    days: int = typer.Option(30, "--days", "-d", min=1, max=90, help="Number of days to look back."),
    output: str = typer.Option("table", "--output", "-o", help="Output format: table, json, csv."),
) -> None:
    """List detected cost and utilization anomalies."""
    with connect() as client:
        result = client.list_anomalies(days=days)
    anomalies = result["anomalies"]

    if output == "json":
        as_json(result)
        return
    if output == "csv":
        print_csv(_FIELDS, [[a.get(f) for f in _FIELDS] for a in anomalies])
        return
    if not anomalies:
        console.print(f"[dim]No anomalies in the last {days} days.[/dim]")
        return

    rows = []
    for a in anomalies:
        colour = _COLOURS.get(a["severity"], "green")
        rows.append([
            a.get("date") or "—",
            f"[{colour}]{a['severity']}[/{colour}]",
            a.get("provider") or "—",
            a.get("gpu_type") or "—",
            a["message"],
        ])
    print_table(["Date", "Severity", "Provider", "GPU", "What happened"], rows, title="Anomalies")
