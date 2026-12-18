"""Shared by the commands."""

from __future__ import annotations

import csv
import sys

from heliox_cli.client import HelioxClient
from heliox_cli.config import get_api_key, get_api_url
from heliox_cli.output import print_error


def connect() -> HelioxClient:
    """A client using the stored API key; stops with a hint when there is none."""
    api_key = get_api_key()
    if not api_key:
        print_error("Not logged in. Run `heliox auth login` first.")
    return HelioxClient(api_url=get_api_url(), api_key=api_key)


def print_csv(headers: list, rows: list) -> None:
    writer = csv.writer(sys.stdout, lineterminator="\n")
    writer.writerow(headers)
    writer.writerows(rows)


def usd(value: object) -> str:
    return f"${float(value or 0):,.2f}"
