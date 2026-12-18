"""heliox costs — summary, by-gpu, history."""

from __future__ import annotations

from collections import defaultdict

import typer
from rich.console import Console
from rich.text import Text

from heliox_cli.commands._common import connect, print_csv, usd
from heliox_cli.output import as_json, format_delta, print_sparkline, print_table

app = typer.Typer(help="Query GPU cost data.")
console = Console()

_OUTPUT_HELP = "Output format: table (default), json, csv."
_DAYS = typer.Option(30, "--days", "-d", min=1, max=365, help="Number of days to include.")


@app.command()
def summary(
    days: int = _DAYS,
    output: str = typer.Option("table", "--output", "-o", help="Output format: table (default), json."),
) -> None:
    """Show total GPU spend, what cost most, this month's budgets and recent anomalies."""
    with connect() as client:
        data = client.get_resources(days=days)
        budgets = client.get_budget_status()
        anomalies = client.list_anomalies(days=min(days, 90))["anomalies"]

    if output == "json":
        as_json({**data["summary"], "budgets": budgets, "anomalies": anomalies})
        return

    total, previous = data["summary"]["total_cost_usd"], data["summary"]["previous_total_cost_usd"]
    rows = [["Total spend", Text.from_markup(f"{usd(total)}  {format_delta(total, previous)}".strip())]]
    if data["resources"]:
        top = max(data["resources"], key=lambda r: r["cost_usd"])
        rows.append(["Top GPU type", f"{top['provider']} {top['gpu_type']} ({usd(top['cost_usd'])})"])
        rows.append(["Idle waste", usd(sum(r["idle_waste_usd"] for r in data["resources"]))])
    for b in budgets:
        rows.append([
            f"Budget {b['policy']['project'] or b['policy']['environment']}",
            f"{b['percent_used']:.0f}% of {usd(b['budget_usd'])} this month",
        ])
    rows.append(["Anomalies", str(len(anomalies))])

    print_table(["Metric", "Value"], rows, title=f"GPU Spend — Last {days} days")
    if anomalies:
        console.print("  [dim]Run [bold]heliox anomalies list[/bold] to see them.[/dim]\n")


@app.command(name="by-gpu")
def by_gpu(
    days: int = _DAYS,
    limit: int = typer.Option(10, "--limit", "-n", min=1, help="Number of rows to show."),
    output: str = typer.Option("table", "--output", "-o", help=_OUTPUT_HELP),
) -> None:
    """Show spend, GPU hours and utilization per provider and GPU type."""
    with connect() as client:
        resources = client.get_resources(days=days)["resources"]
    resources = sorted(resources, key=lambda r: r["cost_usd"], reverse=True)[:limit]

    if output == "json":
        as_json(resources)
        return
    if output == "csv":
        fields = ["provider", "gpu_type", "cost_usd", "allocated_gpu_hours", "utilization_percent", "idle_waste_usd"]
        print_csv(fields, [[r[f] for f in fields] for r in resources])
        return
    if not resources:
        console.print("[dim]No cost data for the selected period.[/dim]")
        return

    # Hours and utilization are measured by the agent: without it they are unknown, not zero
    rows = [
        [
            r["provider"],
            r["gpu_type"],
            usd(r["cost_usd"]),
            "—" if r["allocated_gpu_hours"] is None else f"{r['allocated_gpu_hours']:,.1f}",
            "—" if r["utilization_percent"] is None else f"{r['utilization_percent']:.1f}%",
            usd(r["idle_waste_usd"]),
        ]
        for r in resources
    ]
    print_table(
        ["Provider", "GPU", "Spend", "GPU Hours", "Utilization", "Idle Waste"],
        rows,
        title=f"Cost by GPU Type — Last {days} days",
    )


@app.command()
def history(
    days: int = typer.Option(90, "--days", "-d", min=1, max=365, help="Number of days of history to show."),
    output: str = typer.Option("table", "--output", "-o", help=_OUTPUT_HELP),
) -> None:
    """Show daily cost history with a sparkline trend."""
    with connect() as client:
        snapshots = client.get_cost_history(days=days)

    daily: dict[str, float] = defaultdict(float)
    for s in snapshots:
        daily[s["date"]] += float(s["cost_usd"])
    by_day = sorted(daily.items())

    if output == "json":
        as_json([{"date": d, "cost_usd": round(c, 2)} for d, c in by_day])
        return
    if output == "csv":
        print_csv(["date", "cost_usd"], [[d, f"{c:.2f}"] for d, c in by_day])
        return
    if not by_day:
        console.print("[dim]No cost history data.[/dim]")
        return

    console.print(f"\n  [bold cyan]Trend:[/bold cyan] {print_sparkline([c for _, c in by_day])}\n")
    print_table(["Date", "Daily Spend"], [[d, usd(c)] for d, c in by_day[-30:]], title="Daily Cost History")
