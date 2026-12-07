"""Grounding check for LLM-written customer text: every date, number and reference must come from facts.

Customer-facing hallucinations (a wrong date, quantity or price) are the costliest failure mode of a
comms agent, so LLM drafts are accepted only when this check passes; otherwise the template is used.
"""

from __future__ import annotations

import re
from datetime import date
from typing import Any

from src.agents.communications.templates import fmt_date

_ISO = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")
_HUMAN_DATE = re.compile(
    r"\b(\d{1,2})\s+(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?,?\s+(\d{4})\b", re.IGNORECASE
)
_MONTH_FIRST = re.compile(
    r"\b(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})\b", re.IGNORECASE
)
_NUMBER = re.compile(r"(?<![\w.])(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d+))?(?![\w])")
_MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}


def _walk(value: Any, out: list[Any]) -> None:
    if isinstance(value, dict):
        for v in value.values():
            _walk(v, out)
    elif isinstance(value, list | tuple | set):
        for v in value:
            _walk(v, out)
    else:
        out.append(value)


def allowed_tokens(facts: dict[str, Any]) -> tuple[set[str], set[str]]:
    """Return (allowed ISO dates, allowed normalised numbers) derivable from facts."""
    leaves: list[Any] = []
    _walk(facts, leaves)
    dates: set[str] = set()
    numbers: set[str] = set()
    for leaf in leaves:
        if leaf is None or isinstance(leaf, bool):
            continue
        if isinstance(leaf, date):
            dates.add(leaf.isoformat())
            continue
        text = str(leaf)
        for iso in _ISO.findall(text):
            dates.add(iso)
        for m in _NUMBER.finditer(_ISO.sub(" ", text)):
            numbers.add(_norm_number(m))
    return dates, numbers


def _norm_number(m: re.Match[str]) -> str:
    whole = m.group(1).replace(",", "")
    frac = (m.group(2) or "").rstrip("0")
    return f"{int(whole)}.{frac}" if frac else str(int(whole))


def _found_dates(text: str) -> list[str]:
    out = list(_ISO.findall(text))
    for d, mon, y in _HUMAN_DATE.findall(text):
        out.append(date(int(y), _MONTHS[mon[:3].lower()], int(d)).isoformat())
    for mon, d, y in _MONTH_FIRST.findall(text):
        out.append(date(int(y), _MONTHS[mon[:3].lower()], int(d)).isoformat())
    return out


def check_grounding(text: str, facts: dict[str, Any], *, extra_allowed_numbers: set[str] | None = None) -> list[str]:
    """Return a list of ungrounded tokens (empty list == grounded)."""
    dates, numbers = allowed_tokens(facts)
    numbers |= extra_allowed_numbers or set()
    problems: list[str] = []
    for d in _found_dates(text):
        if d not in dates:
            problems.append(f"date:{d}")
    stripped = _ISO.sub(" ", text)
    stripped = _HUMAN_DATE.sub(" ", stripped)
    stripped = _MONTH_FIRST.sub(" ", stripped)
    for m in _NUMBER.finditer(stripped):
        n = _norm_number(m)
        if n not in numbers:
            problems.append(f"number:{m.group(0)}")
    return problems


def template_date_strings(facts: dict[str, Any]) -> set[str]:
    """Human-format renderings of fact dates (for prompts that ask the LLM to reuse them verbatim)."""
    dates, _ = allowed_tokens(facts)
    return {fmt_date(d) for d in dates}
