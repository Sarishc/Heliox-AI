"""Heliox counts in US dollars and converts nothing, so an amount in another currency is refused (HLX-087)."""

from typing import Annotated, Any, Iterable

from pydantic import BeforeValidator
from pydantic_core import PydanticCustomError

from app.integrations.base import IntegrationSyncError

REFUSED = "Heliox counts costs in US dollars (USD) and does not convert other currencies"


def _only_usd(value: Any) -> str:
    code = str(value or "").strip().upper()
    if code not in ("", "USD"):
        raise PydanticCustomError("currency_not_usd", REFUSED)
    return "USD"


# For what is sent to us. Without the field, or with an empty one, the amount is what cost_usd says: dollars.
UsdOnly = Annotated[str, BeforeValidator(_only_usd)]


def refuse_other_currencies(provider: str, account: str, currencies: Iterable[str]) -> None:
    """Fail a sync before it saves anything: totals that leave out part of the bill would look complete."""
    others = sorted({(c or "").strip().upper() or "an unknown currency" for c in currencies} - {"USD"})
    if others:
        raise IntegrationSyncError(
            f"{account} is billed in {', '.join(others)}, not in US dollars. {REFUSED}. Nothing was imported.",
            provider=provider,
            operation="sync",
        )
