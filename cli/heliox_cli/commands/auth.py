"""heliox auth — login, logout, whoami."""

from __future__ import annotations

import socket

import typer
from rich.console import Console
from rich.markup import escape
from rich.prompt import Prompt

from heliox_cli.client import APIError, HelioxClient
from heliox_cli.config import (
    delete_api_key,
    get_api_url,
    get_api_key,
    load_config,
    save_api_key,
    save_config,
)
from heliox_cli.output import print_error, print_success

app = typer.Typer(help="Authenticate with the Heliox API.")
console = Console()


@app.command()
def login(
    email: str = typer.Option("", "--email", "-e", help="Your Heliox account email."),
    api_url: str = typer.Option("", "--api-url", help="Override the API URL for this login."),
) -> None:
    """Log in and store credentials. Prompts for email and password."""
    url = (api_url or get_api_url()).rstrip("/")

    if not email:
        email = Prompt.ask("[cyan]Email[/cyan]")
    password = Prompt.ask("[cyan]Password[/cyan]", password=True)

    with HelioxClient(api_url=url) as client:
        try:
            client.login(email, password)
            me = client.whoami()
            if not me["team_id"]:
                print_error("You're signed in, but you don't belong to a team yet. Create one in the web app.")
            team = client.get_team(me["team_id"])
            # Commands use a key of their own, so signing out of the web app doesn't stop them
            name = f"Heliox CLI on {socket.gethostname()}"[:100]
            key = client.create_api_key(team["id"], name, earlier_id=load_config().key_id)
        except APIError as exc:
            print_error(str(exc))

    save_api_key(key["api_key"])
    cfg = load_config()
    cfg.key_id = key["id"]
    cfg.api_url, cfg.team_id, cfg.team_name, cfg.email = url, team["id"], team["name"], email
    save_config(cfg)
    print_success(f"Logged in as [bold]{escape(email)}[/bold] ([cyan]{escape(team['name'])}[/cyan])")


@app.command()
def logout() -> None:
    """Clear stored credentials from this machine. The key stays valid until revoked in Settings."""
    cfg = load_config()
    email = cfg.email or "unknown"

    delete_api_key()

    cfg.team_id = ""
    cfg.email = ""
    cfg.team_name = ""
    save_config(cfg)

    print_success(f"Logged out ({email}).")


@app.command()
def whoami() -> None:
    """Show the currently authenticated user and team."""
    api_url = get_api_url()
    api_key = get_api_key()

    if not api_key:
        print_error("Not logged in. Run `heliox auth login` first.")

    cfg = load_config()

    with HelioxClient(api_url=api_url, api_key=api_key) as client:
        me = client.whoami()

    console.print()
    console.print(f"  [bold]Email[/bold]     {cfg.email or '—'}")
    console.print(f"  [bold]Team[/bold]      {escape(cfg.team_name) or me.get('team_id', '—')}")
    console.print(f"  [bold]Team ID[/bold]   {me.get('team_id', '—')}")
    console.print(f"  [bold]Role[/bold]      {me.get('role', '—')}")
    console.print(f"  [bold]API URL[/bold]   {api_url}")
    console.print()
