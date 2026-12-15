"""Shared pieces for every document: exact money arithmetic, Indian number formatting, GST place of supply,
and the consistency-check result type.

All amounts are ``Decimal`` rounded half-up to the paisa; database floats are converted through ``str`` so
``590.95`` stays ``590.95`` instead of its binary approximation.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Literal

PAISA = Decimal("0.01")


def money(value: Any) -> Decimal:
    """Convert a DB number (float/int/Decimal/str/None) to a Decimal rounded to 2 places."""
    if value is None or value == "":
        return Decimal("0.00")
    return Decimal(str(value)).quantize(PAISA, rounding=ROUND_HALF_UP)


def qty(value: Any) -> Decimal:
    if value is None or value == "":
        return Decimal("0")
    return Decimal(str(value))


def fmt_inr(value: Decimal | float | int, *, decimals: int = 2) -> str:
    """Indian digit grouping: 1234567.5 -> '12,34,567.50'."""
    d = Decimal(str(value)).quantize(Decimal(1).scaleb(-decimals), rounding=ROUND_HALF_UP)
    sign = "-" if d < 0 else ""
    whole, _, frac = f"{abs(d):.{decimals}f}".partition(".")
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        groups: list[str] = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        whole = ",".join([*groups, tail])
    return f"{sign}{whole}.{frac}" if decimals else f"{sign}{whole}"


def fmt_amount(value: Decimal | float | int, currency: str = "INR") -> str:
    """INR uses Indian grouping (lakh/crore); other currencies use international grouping (thousand/million)."""
    if currency.upper() == "INR":
        return fmt_inr(value)
    return f"{Decimal(str(value)).quantize(PAISA, rounding=ROUND_HALF_UP):,.2f}"


def fmt_qty(value: Decimal | float | int) -> str:
    d = Decimal(str(value))
    return fmt_inr(d, decimals=0) if d == d.to_integral_value() else fmt_inr(d, decimals=3)


_ONES = ["", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine", "Ten", "Eleven", "Twelve",
         "Thirteen", "Fourteen", "Fifteen", "Sixteen", "Seventeen", "Eighteen", "Nineteen"]
_TENS = ["", "", "Twenty", "Thirty", "Forty", "Fifty", "Sixty", "Seventy", "Eighty", "Ninety"]


def _below_thousand(n: int) -> str:
    words = []
    if n >= 100:
        words.append(f"{_ONES[n // 100]} Hundred")
        n %= 100
    if n >= 20:
        words.append(_TENS[n // 10] + (f" {_ONES[n % 10]}" if n % 10 else ""))
    elif n:
        words.append(_ONES[n])
    return " ".join(words)


def _international_words(n: int) -> str:
    if n == 0:
        return "Zero"
    parts = []
    for unit, size in (("Billion", 1_000_000_000), ("Million", 1_000_000), ("Thousand", 1_000)):
        if n >= size:
            parts.append(f"{_international_words(n // size) if n // size >= 1000 else _below_thousand(n // size)} {unit}")
            n %= size
    if n:
        parts.append(_below_thousand(n))
    return " ".join(parts)


def amount_in_words(value: Decimal, currency: str = "INR") -> str:
    """INR: 'Rupees Three Lakh Fifty Four Thousand ... and Paise Fifty Only' (Indian system).
    Other currencies: 'USD Nineteen Thousand Five Hundred Eighty Three and Cents Twenty Only' (international)."""
    d = money(value)
    rupees = int(d)
    paise = int((d - rupees) * 100)
    if currency.upper() != "INR":
        return (f"{currency.upper()} {_international_words(rupees)}"
                + (f" and Cents {_below_thousand(paise)}" if paise else "") + " Only")
    if rupees == 0:
        text = "Zero"
    else:
        parts, n = [], rupees
        for unit, size in (("Crore", 10_000_000), ("Lakh", 100_000), ("Thousand", 1_000)):
            if n >= size:
                count = n // size
                # crores can exceed 99, so spell the count recursively with the same scheme
                spelled = _indian_words(count) if unit == "Crore" else _below_thousand(count)
                parts.append(f"{spelled} {unit}")
                n %= size
        if n:
            parts.append(_below_thousand(n))
        text = " ".join(parts)
    return f"Rupees {text}" + (f" and Paise {_below_thousand(paise)}" if paise else "") + " Only"


def _indian_words(n: int) -> str:
    return amount_in_words(Decimal(n)).removeprefix("Rupees ").removesuffix(" Only")


# ---------------------------------------------------------------------------
# GST place of supply
# ---------------------------------------------------------------------------


def gstin_state_code(gstin: str | None) -> str | None:
    """First two digits of a GSTIN are the state code (e.g. 33 = Tamil Nadu)."""
    g = (gstin or "").strip()
    return g[:2] if len(g) == 15 and g[:2].isdigit() else None


def gstin_format_ok(gstin: str | None) -> bool:
    """Structural check: 2-digit state, 10-char PAN (5 letters, 4 digits, 1 letter), entity digit, 'Z', checksum."""
    g = (gstin or "").strip().upper()
    return (
        len(g) == 15 and g[:2].isdigit() and g[2:7].isalpha() and g[7:11].isdigit() and g[11].isalpha()
        and g[12].isalnum() and g[13] == "Z" and g[14].isalnum()
    )


def supply_type(supplier_country: str | None, supplier_gstin: str | None, buyer_gstin: str | None) -> str:
    """'import', 'intra_state' (CGST + SGST) or 'inter_state' (IGST); 'unknown' when a GSTIN is missing."""
    if (supplier_country or "IN").upper() != "IN":
        return "import"
    a, b = gstin_state_code(supplier_gstin), gstin_state_code(buyer_gstin)
    if not a or not b:
        return "unknown"
    return "intra_state" if a == b else "inter_state"


SUPPLY_LABEL = {
    "import": "Import (IGST and customs duty at the port of entry)",
    "intra_state": "Intra-state supply (CGST + SGST)",
    "inter_state": "Inter-state supply (IGST)",
    "unknown": "Not determined (GSTIN missing)",
}


# ---------------------------------------------------------------------------
# Consistency checks
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Check:
    code: str
    severity: Literal["blocking", "warning", "info"]
    message: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def blocking_count(checks: list[Check]) -> int:
    return sum(1 for c in checks if c.severity == "blocking")
