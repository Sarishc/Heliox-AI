"""heliox jobs — list, show."""

from __future__ import annotations

from typing import Optional

import typer
from rich.console import Console
from rich.text import Text

from heliox_cli.commands._common import connect, print_csv
from heliox_cli.output import as_json, print_table

app = typer.Typer(help="Inspect GPU jobs.")
console = Console()

_FIELDS = ["id", "job_id", "model_name", "status", "provider", "gpu_type", "start_time"]


def _status_badge(status: str) -> Text:
    colours = {
        "running": "[bold green]●[/bold green]",
        "completed": "[green]✓[/green]",
        "failed": "[bold red]✗[/bold red]",
        "pending": "[yellow]○[/yellow]",
    }
    return Text.from_markup(f"{colours.get(status, '')} {status}".strip())


@app.command(name="list")
def list_jobs(
    limit: int = typer.Option(20, "--limit", "-n", min=1, max=100, help="Maximum number of jobs to return."),
    status: Optional[str] = typer.Option(
        None, "--status", "-s", help="Filter by status: pending, running, completed, failed, cancelled."
    ),
    output: str = typer.Option("table", "--output", "-o", help="Output format: table, json, csv."),
) -> None:
    """List GPU jobs, newest first."""
    with connect() as client:
        jobs = client.list_jobs(limit=limit, status=status)

    if output == "json":
        as_json(jobs)
        return
    if output == "csv":
        print_csv(_FIELDS, [[j[f] for f in _FIELDS] for j in jobs])
        return
    if not jobs:
        console.print("[dim]No jobs found.[/dim]")
        return

    rows = [
        [
            j["id"],
            j["job_id"],
            j["model_name"],
            _status_badge(j["status"]),
            j["provider"],
            j["gpu_type"],
            (j["start_time"] or "—")[:10],
        ]
        for j in jobs
    ]
    print_table(["ID", "Job", "Model", "Status", "Provider", "GPU", "Started"], rows, title="GPU Jobs")


@app.command()
def show(
    job_id: str = typer.Argument(..., help="The ID shown by `heliox jobs list`."),
    output: str = typer.Option("table", "--output", "-o", help="Output format: table, json."),
) -> None:
    """Show detailed information about a single job."""
    with connect() as client:
        job = client.get_job(job_id)

    if output == "json":
        as_json(job)
        return
    print_table(
        ["Field", "Value"],
        [
            ["ID", job["id"]],
            ["Job", job["job_id"]],
            ["Model", job["model_name"]],
            ["Status", _status_badge(job["status"])],
            ["Provider", job["provider"]],
            ["GPU Type", job["gpu_type"]],
            ["GPUs", str(job.get("gpu_count") or "—")],
            ["Project", job["project"] or "—"],
            ["Environment", job["environment"] or "—"],
            ["Started", job["start_time"] or "—"],
            ["Ended", job["end_time"] or "—"],
        ],
    )
