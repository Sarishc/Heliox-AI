"""Read cloud bills in FOCUS, the billing format that many clouds share (https://focus.finops.org).

What counts as spend: the amortised cost (EffectiveCost, else BilledCost) of usage and purchases, on the day it
was used. Taxes, credits and adjustments are left out, as the other connectors leave them out: they say nothing
about what the GPUs cost. Their sum is reported, so that a difference to the invoice can be explained.
"""

import csv
import hashlib
import io
import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Dict, Iterable, Iterator, Mapping, Optional, Set, TextIO, Tuple

from app.core.gpu_names import azure_meter_gpu, aws_instance_gpu, card_in, gcp_sku_gpu

Row = Mapping[str, Optional[str]]

REQUIRED = ("ChargePeriodStart", "BillingCurrency", "ChargeCategory")
COUNTED = frozenset({"usage", "purchase"})
_PROVIDERS = {
    "aws": "aws",
    "amazon": "aws",
    "microsoft": "azure",
    "azure": "azure",
    "google": "gcp",
    "gcp": "gcp",
}
# What the GPU can be read from, most telling first
_GPU_COLUMNS = ("SkuPriceDetails", "SkuMeter", "SkuId", "x_SkuDescription", "ChargeDescription", "ServiceSubcategory")
# Azure sells disks by size, "P4" and "P40" among them, and lists them under compute
_DISK = re.compile(r"\b(?:disks?|ssd|hdd|snapshots?)\b", re.I)
_GPU_CATEGORIES = frozenset({"", "compute", "ai and machine learning", "containers"})
# Together they name one charge. A newer file that has it again replaces it.
_IDENTITY = (
    "ChargePeriodStart ChargePeriodEnd BillingAccountId SubAccountId ResourceId SkuId SkuPriceId SkuMeter "
    "ChargeCategory ChargeClass ChargeDescription PricingCategory CommitmentDiscountId CommitmentDiscountStatus "
    "CapacityReservationId CapacityReservationStatus x_ContainerId"
).split()


class FocusError(ValueError):
    """The file isn't a usable FOCUS bill; the message says why, for the customer."""


@dataclass
class Charge:
    provider: str
    day: date
    gpu_type: str
    cost: Decimal
    currency: str
    counted: bool
    usage: bool = True
    commitment_id: Optional[str] = None
    commitment_name: Optional[str] = None
    unused: bool = False


@dataclass
class Charges:
    """Charges from one or more files, where the newest file wins for a charge that several contain."""

    rows: int = 0
    _by_key: Dict[bytes, Charge] = field(default_factory=dict)

    def add_file(self, rows: Iterable[Row], first: Optional[date] = None, end: Optional[date] = None) -> None:
        """Add a file that is *older* than those added before. Only days from `first` up to, not including, `end`."""
        known = set(self._by_key)
        for row in rows:
            charge = read_charge(row)
            if (first and charge.day < first) or (end and charge.day >= end):
                continue
            # A digest: the names themselves would take most of the memory of a big bill
            identity = "\x1f".join((row.get(name) or "") for name in _IDENTITY)
            key = hashlib.blake2b(identity.encode(), digest_size=16).digest()
            if key in known:
                continue
            self.rows += 1
            earlier = self._by_key.get(key)
            if earlier is not None:  # the same charge in several lines of one file adds up
                charge.cost += earlier.cost
            self._by_key[key] = charge

    def __iter__(self) -> Iterator[Charge]:
        return iter(self._by_key.values())

    @property
    def currencies(self) -> Set[str]:
        """Of amounts that count for something: some clouds leave the currency out of lines that cost nothing."""
        return {charge.currency for charge in self if charge.currency or charge.cost}

    def _by_day(self) -> Dict[Tuple[str, date, str], Decimal]:
        costs: Dict[Tuple[str, date, str], Decimal] = defaultdict(Decimal)
        for charge in self:
            if charge.counted:
                costs[(charge.provider, charge.day, charge.gpu_type)] += charge.cost
        return costs

    def daily_costs(self) -> Dict[Tuple[str, date, str], Decimal]:
        """{(provider, day, GPU): dollars}"""
        return {key: cost for key, cost in self._by_day().items() if cost > 0}

    @property
    def refunds(self) -> Decimal:
        """What came back on days that were refunded more than they cost: such a day can't be stored."""
        return -sum((cost for cost in self._by_day().values() if cost < 0), Decimal(0))

    @property
    def left_out(self) -> Decimal:
        return sum((charge.cost for charge in self if not charge.counted), Decimal(0))


def is_focus(header: Iterable[str]) -> bool:
    return {"ChargePeriodStart", "ChargeCategory"} <= set(header)


class _Bill(csv.DictReader):
    """Rows of a bill. Exports from a database write the word NULL where a value is missing."""

    def __next__(self):
        return {k: None if v in ("NULL", "null") else v for k, v in super().__next__().items()}


def open_csv(source: TextIO) -> csv.DictReader:
    reader = _Bill(source)
    header = set(reader.fieldnames or ())
    missing = [name for name in REQUIRED if name not in header]
    if not header & {"EffectiveCost", "BilledCost"}:
        missing.append("EffectiveCost")
    if missing:
        raise FocusError(f"This isn't a complete FOCUS file. Missing: {', '.join(missing)}.")
    return reader


def read_file(source: TextIO) -> Charges:
    charges = Charges()
    try:
        charges.add_file(open_csv(source))
    except csv.Error as exc:
        raise FocusError(f"The file can't be read as CSV: {exc}") from exc
    return charges


def read_text(text: str) -> Charges:
    return read_file(io.StringIO(text))


def read_day(value: Optional[str]) -> date:
    """The UTC day a charge period starts on."""
    text = (value or "").strip().replace(" UTC", "+00:00").replace("Z", "+00:00")
    try:
        at = datetime.fromisoformat(text)
    except ValueError:
        raise FocusError(f"ChargePeriodStart has a value that isn't a date: {text[:40]!r}.") from None
    return (at.astimezone(timezone.utc) if at.tzinfo else at).date()


def _money(row: Row) -> Decimal:
    for name in ("EffectiveCost", "BilledCost"):
        text = (row.get(name) or "").strip()
        if text:
            try:
                amount = Decimal(text)
            except InvalidOperation:
                amount = Decimal("NaN")
            if not amount.is_finite():
                raise FocusError(f"{name} has a value that isn't a number: {text[:40]!r}.")
            return amount
    return Decimal(0)


def provider_of(row: Row) -> str:
    name = next((row[c] for c in ("ServiceProviderName", "ProviderName", "PublisherName") if row.get(c)), None)
    words = re.split(r"[^a-z0-9]+", (name or "").lower())
    known = next((_PROVIDERS[word] for word in words if word in _PROVIDERS), None)
    return known or "-".join(w for w in words if w not in ("", "inc", "cloud", "ai", "labs"))[:100] or "unknown"


def gpu_of(row: Row, provider: str) -> str:
    """The GPU a charge pays for, or "compute" or "other" if it pays for something else."""
    category = (row.get("ServiceCategory") or "").strip().lower()
    if category not in _GPU_CATEGORIES:
        return "other"
    fallback = "compute" if category == "compute" else "other"
    if any(_DISK.search(row.get(column) or "") for column in _GPU_COLUMNS):
        return fallback
    for column in _GPU_COLUMNS:
        text = row.get(column) or ""
        found = card_in(text)
        if not found and provider == "gcp":
            found = gcp_sku_gpu(text)
        if not found and provider == "azure":
            found = azure_meter_gpu(text)
        if not found and provider == "aws":
            found = next(filter(None, map(aws_instance_gpu, re.findall(r"[\w-]+\.[\w-]+", text))), None)
        if found:
            return found
    return fallback


def read_charge(row: Row) -> Charge:
    provider = provider_of(row)
    reservation = row.get("CapacityReservationId") or None
    commitment = row.get("CommitmentDiscountId") or reservation
    status = row.get("CapacityReservationStatus") if reservation else row.get("CommitmentDiscountStatus")
    return Charge(
        provider=provider,
        day=read_day(row.get("ChargePeriodStart")),
        gpu_type=gpu_of(row, provider),
        cost=_money(row),
        currency=(row.get("BillingCurrency") or "").strip().upper(),
        counted=(row.get("ChargeCategory") or "").strip().lower() in COUNTED,
        usage=(row.get("ChargeCategory") or "").strip().lower() == "usage",
        commitment_id=commitment,
        commitment_name=row.get("CommitmentDiscountName") or None,
        unused=(status or "").strip().lower() == "unused",
    )
