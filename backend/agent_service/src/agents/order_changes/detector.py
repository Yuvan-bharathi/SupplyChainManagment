"""Deterministic change-intent detection and fallback extraction for amendment/cancellation emails.

The detector is deliberately conservative: it only fires when the email both (a) references a PO /
order number and (b) carries explicit change language. Everything else continues down the normal
intake path, so a false negative degrades to today's behaviour while a false positive is impossible
without a matching existing order (checked by the matcher).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from typing import Any

# The captured token must contain a digit, so "PO Box" or "purchase order details" never match.
PO_RE = re.compile(
    r"\b(?:PO|P\.O\.|purchase\s+order)\s*(?:no\.?|number|#|:)?\s*[:#-]?\s*((?=[A-Z0-9\-/]*\d)[A-Z0-9][A-Z0-9\-/]{1,30})",
    re.IGNORECASE,
)
ORDER_REF_RE = re.compile(r"\b(SO-E?\d{4,8})\b", re.IGNORECASE)

CANCEL_RE = re.compile(r"\b(cancel(?:led|lation|ling)?|withdraw(?:n)?|void|no longer (?:need|require))\b", re.IGNORECASE)
CHANGE_RE = re.compile(
    r"\b(amend(?:ed|ment)?|revis(?:e|ed|ion)|chang(?:e|ed|ing)|modif(?:y|ied|ication)|updat(?:e|ed)|"
    r"increase|reduc(?:e|tion)|decrease|reschedul(?:e|ed)|postpon(?:e|ed)|prepon(?:e|ed)|bring forward|"
    r"push (?:back|out)|delay (?:the|our) (?:order|delivery)|instead of)\b",
    re.IGNORECASE,
)
QTY_FROM_TO_RE = re.compile(
    r"(?:qty|quantity|units?|pcs|pieces)?\s*(?:from)\s*(\d[\d,]*)\s*(?:units?|pcs|pieces|nos)?\s*(?:to)\s*(\d[\d,]*)",
    re.IGNORECASE,
)
QTY_TO_RE = re.compile(r"(?:qty|quantity)\s*(?:to|=|:|of)\s*(\d[\d,]*)", re.IGNORECASE)
DATE_ISO_RE = re.compile(r"\b(20\d{2}-\d{2}-\d{2})\b")
_DMY_RE = re.compile(r"\b(\d{1,2})[/.-](\d{1,2})[/.-](20\d{2})\b")
_DMONY_RE = re.compile(
    r"\b(\d{1,2})(?:st|nd|rd|th)?\s+(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?,?\s+(20\d{2})\b", re.IGNORECASE
)
_MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}

# Phrases that indicate a new PO rather than a change, to avoid stealing normal order emails.
NEW_ORDER_RE = re.compile(r"\b(new (?:purchase )?order|please (?:accept|find) (?:our|the attached) (?:new )?(?:purchase order|po))\b", re.IGNORECASE)


@dataclass
class ChangeIntent:
    is_change: bool
    change_type: str | None = None
    confidence: float = 0.0
    po_numbers: list[str] = field(default_factory=list)
    order_refs: list[str] = field(default_factory=list)
    signals: list[str] = field(default_factory=list)


def _dates_in(text: str) -> list[date]:
    """All dates in the text in order of appearance (ISO, day-first numeric, '20 Dec 2026')."""
    found: list[tuple[int, date]] = []
    for m in DATE_ISO_RE.finditer(text):
        try:
            found.append((m.start(), date.fromisoformat(m.group(1))))
        except ValueError:
            pass
    for m in _DMY_RE.finditer(text):
        d, mo, y = m.groups()
        try:
            found.append((m.start(), date(int(y), int(mo), int(d))))  # day-first (India/EU convention)
        except ValueError:
            pass
    for m in _DMONY_RE.finditer(text):
        d, mon, y = m.groups()
        try:
            found.append((m.start(), date(int(y), _MONTHS[mon[:3].lower()], int(d))))
        except ValueError:
            pass
    return [d for _, d in sorted(found, key=lambda t: t[0])]


def detect_change_intent(subject: str, body: str) -> ChangeIntent:
    text = f"{subject}\n{body}"
    po_numbers = sorted({m.group(1).strip().rstrip(".,").upper() for m in PO_RE.finditer(text)})
    order_refs = sorted({m.group(1).upper() for m in ORDER_REF_RE.finditer(text)})
    signals: list[str] = []
    if not po_numbers and not order_refs:
        return ChangeIntent(False, signals=["no_reference"])
    if NEW_ORDER_RE.search(text) and not CANCEL_RE.search(subject):
        return ChangeIntent(False, po_numbers=po_numbers, order_refs=order_refs, signals=["new_order_language"])

    change_type: str | None = None
    conf = 0.0
    if CANCEL_RE.search(text):
        change_type, conf = "cancel", 0.85
        signals.append("cancel_language")
        if CANCEL_RE.search(subject):
            conf = 0.95
            signals.append("cancel_in_subject")
    elif CHANGE_RE.search(text):
        signals.append("change_language")
        if QTY_FROM_TO_RE.search(text) or QTY_TO_RE.search(text):
            change_type, conf = "quantity_change", 0.85
            signals.append("quantity_pattern")
        elif _dates_in(text) and re.search(r"\b(deliver|delivery|dispatch|ship|date|reschedul|postpon|prepon)", text, re.IGNORECASE):
            change_type, conf = "date_change", 0.8
            signals.append("date_pattern")
        elif re.search(r"\b(address|ship to|deliver to)\b", text, re.IGNORECASE):
            change_type, conf = "address_change", 0.7
            signals.append("address_pattern")
        else:
            change_type, conf = "other", 0.6
        if CHANGE_RE.search(subject):
            conf = min(0.95, conf + 0.05)
            signals.append("change_in_subject")
    if change_type is None:
        return ChangeIntent(False, po_numbers=po_numbers, order_refs=order_refs, signals=signals or ["no_change_language"])
    return ChangeIntent(True, change_type, conf, po_numbers, order_refs, signals)


def fallback_extract(change_type: str, subject: str, body: str) -> list[dict[str, Any]]:
    """Best-effort deterministic extraction of requested changes (used when the LLM is unavailable)."""
    text = f"{subject}\n{body}"
    if change_type == "cancel":
        return [{"field": "status", "old": None, "new": "cancelled"}]
    if change_type == "quantity_change":
        m = QTY_FROM_TO_RE.search(text)
        if m:
            return [{"field": "quantity", "old": int(m.group(1).replace(",", "")), "new": int(m.group(2).replace(",", ""))}]
        m2 = QTY_TO_RE.search(text)
        if m2:
            return [{"field": "quantity", "old": None, "new": int(m2.group(1).replace(",", ""))}]
    if change_type == "date_change":
        dates = _dates_in(text)
        if dates:
            return [{"field": "requested_date", "old": dates[0].isoformat() if len(dates) > 1 else None,
                     "new": dates[-1].isoformat()}]
    return [{"field": "unstructured", "old": None, "new": body.strip()[:1000]}]
