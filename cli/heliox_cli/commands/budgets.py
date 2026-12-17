"""heliox budgets — list, set, status."""

from __future__ import annotations

from enum import Enum

import typer
from rich.console import Console
from rich.markup import escape
from rich.text import Text

from heliox_cli.commands._common import connect, print_csv, usd
from heliox_cli.output import as_json, print_success, print_table

app = typer.Typer(help="Manage GPU spend budgets.")
console = Console()


class Environment(str, Enum):
    prod = "prod"
    staging = "staging"
    dev = "dev"


def _health_badge(pct: float) -> Text:
    if pct >= 100:
        return Text("● over budget", style="bold red")
    if pct >= 80:
        return Text("● 80%+ used", style="yellow")
    return Text("● healthy", style="green")


@app.command(name="list")
def list_budgets(
    output: str = typer.Option("table", "--output", "-o", help="Output format: table, json, csv."),
) -> None:
    """List all budget policies."""
    with connect() as client:
        budgets = client.list_budgets()

    if output == "json":
        as_json(budgets)
        return
    if not budgets and output != "csv":
        console.print("[dim]No budget policies configured.[/dim]")
        console.print("  Run [bold]heliox budgets set <project> <amount>[/bold] to create one.")
        return

    headers = ["Project", "Environment", "Monthly Limit", "Alert Thresholds", "Active"]
    rows = [
        [
            b["project"] or "all",
            b["environment"],
            usd(b["monthly_budget_usd"]),
            ", ".join(f"{t * 100:.0f}%" for t in b["alert_thresholds"]),
            "yes" if b["is_enabled"] else "no",
        ]
        for b in budgets
    ]
    if output == "csv":
        print_csv(headers, rows)
        return
    print_table(headers, rows, title="Budget Policies")


@app.command(name="set")
def set_budget(
    project: str = typer.Argument(..., help="Project to budget."),
    amount: float = typer.Argument(..., min=0.01, help="Monthly budget limit in USD."),
    environment: Environment = typer.Option(Environment.prod, "--environment", "-e", help="Environment."),
    threshold: float = typer.Option(
        80.0, "--threshold", "-t", min=1, max=150, help="Alert at this percentage, and at 100."
    ),
    output: str = typer.Option("table", "--output", "-o", help="Output format: table, json."),
) -> None:
    """Set a project's monthly budget. Replaces the limit and alerts if it already has one."""
    with connect() as client:
        result = client.set_budget(project, environment.value, amount, threshold)

    if output == "json":
        as_json(result)
        return
    print_success(
        f"Budget set: [bold]{escape(project)}[/bold] ({environment.value}) → "
        f"[bold]{usd(amount)}/month[/bold] (alert at {threshold:.0f}%)"
    )


@app.command()
def status(
    output: str = typer.Option("table", "--output", "-o", help="Output format: table, json."),
) -> None:
    """Show how much of each budget this month has used."""
    with connect() as client:
        statuses = client.get_budget_status()

    if output == "json":
        as_json(statuses)
        return
    if not statuses:
        console.print("[dim]No budget policies configured.[/dim]")
        return

    rows = [
        [
            s["policy"]["project"] or "all",
            s["policy"]["environment"],
            usd(s["mtd_spend_usd"]),
            usd(s["budget_usd"]),
            f"{s['percent_used']:.1f}%",
            usd(s["forecasted_eom_spend_usd"]),
            _health_badge(s["percent_used"]),
        ]
        for s in statuses
    ]
    print_table(
        ["Project", "Environment", "Spent", "Limit", "Used", "Month-end Forecast", "Health"],
        rows,
        title="Budget Status",
    )
