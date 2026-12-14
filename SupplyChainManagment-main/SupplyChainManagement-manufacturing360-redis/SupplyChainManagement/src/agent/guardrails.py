"""Guardrails, validation logic, confidence scoring, and security sanitization."""

import re
from datetime import date, datetime, timedelta
from typing import Any
from src.agent.schemas import OrderPayload, OrderItemPayload, EnquiryPayload


# Regular expressions for sanitization and security
PROMPT_INJECTION_PATTERNS = [
    re.compile(r"ignore\s+(all\s+)?(previous|prior)\s+instructions", re.IGNORECASE),
    re.compile(r"drop\s+table", re.IGNORECASE),
    re.compile(r"delete\s+from", re.IGNORECASE),
    re.compile(r"system\s*prompt", re.IGNORECASE),
    re.compile(r"you\s+are\s+now\s+a", re.IGNORECASE),
    re.compile(r"reveal\s+(secrets|api[_\s]key|credentials|database)", re.IGNORECASE),
    re.compile(r"execute\s+script", re.IGNORECASE),
]

HTML_TAG_RE = re.compile(r"<[^>]+>")


def sanitize_untrusted_text(text: str | None, max_length: int = 20000) -> str:
    """Strip HTML/scripts, trim whitespace, cap length, and wrap safely."""
    if not text:
        return ""
    # Strip HTML tags
    cleaned = HTML_TAG_RE.sub(" ", text)
    # Collapse excess whitespace
    cleaned = re.sub(r"[ \t]+", " ", cleaned)
    cleaned = re.sub(r"\n\s*\n", "\n\n", cleaned).strip()
    # Enforce safe length limit
    if len(cleaned) > max_length:
        cleaned = cleaned[:max_length] + "\n...[truncated]"
    return cleaned


def detect_prompt_injection(text: str) -> bool:
    """Detect common prompt injection or override patterns in untrusted input."""
    if not text:
        return False
    for pattern in PROMPT_INJECTION_PATTERNS:
        if pattern.search(text):
            return True
    return False


def wrap_email_content(subject: str | None, body: str, attachments_text: str = "") -> str:
    """Wrap email contents in explicit untrusted delimiters."""
    parts = ["<email_data>"]
    if subject:
        parts.append(f"<subject>{sanitize_untrusted_text(subject, 1000)}</subject>")
    parts.append(f"<email_body>\n{sanitize_untrusted_text(body)}\n</email_body>")
    if attachments_text.strip():
        parts.append(f"<attachment_text>\n{sanitize_untrusted_text(attachments_text)}\n</attachment_text>")
    parts.append("</email_data>")
    return "\n".join(parts)


def parse_relative_date(text: str, reference_date: date) -> date | None:
    """Parse common relative dates against an email's received date."""
    clean = text.lower().strip()
    
    # "within X weeks" / "in X weeks"
    m_weeks = re.search(r"(?:within|in)\s+(\d+)\s+weeks?", clean)
    if m_weeks:
        num_weeks = int(m_weeks.group(1))
        return reference_date + timedelta(weeks=num_weeks)

    # "within X days" / "in X days"
    m_days = re.search(r"(?:within|in)\s+(\d+)\s+days?", clean)
    if m_days:
        num_days = int(m_days.group(1))
        return reference_date + timedelta(days=num_days)

    # "next friday", "next monday", etc.
    day_names = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
    m_next_day = re.search(r"next\s+(monday|tuesday|wednesday|thursday|friday|saturday|sunday)", clean)
    if m_next_day:
        target_day = day_names.index(m_next_day.group(1))
        current_day = reference_date.weekday()
        days_ahead = (target_day - current_day) % 7
        if days_ahead == 0:
            days_ahead = 7
        return reference_date + timedelta(days=days_ahead)

    # "tomorrow"
    if "tomorrow" in clean:
        return reference_date + timedelta(days=1)

    return None


def calculate_order_confidence(order: OrderPayload, notes: list[str]) -> tuple[float, str]:
    """
    Enforce confidence rules:
    - 0.9+: all required fields explicit
    - 0.75-0.89: minor inference (e.g. relative delivery date)
    - <0.75: missing required fields or ambiguous values -> forces 'needs_review'
    """
    score = 1.0
    status = order.status

    # Check for minor inferences (e.g. relative delivery date parsed)
    if any("relative" in n.lower() or "infer" in n.lower() for n in notes):
        score -= 0.15

    # Check client_name
    if not order.client_name or order.client_name.strip() == "":
        score -= 0.35
        notes.append("Missing client name")

    # Check line items
    if not order.items:
        score -= 0.50
        notes.append("No order items found")
    else:
        for idx, item in enumerate(order.items, start=1):
            if not item.product or item.product.strip() == "":
                score -= 0.30
                notes.append(f"Line item {idx} missing product description")
            
            if item.quantity <= 0:
                score -= 0.30
                notes.append(f"Line item {idx} has invalid quantity: {item.quantity}")

            # Check prices
            if item.unit_price is None and item.line_total is None:
                score -= 0.30
                notes.append(f"Line item {idx} missing both unit_price and line_total")
            elif item.unit_price is not None and item.line_total is not None:
                # Math tolerance check (1%)
                expected_line = item.quantity * item.unit_price
                diff = abs(expected_line - item.line_total)
                if expected_line > 0 and (diff / expected_line) > 0.01:
                    score -= 0.20
                    notes.append(
                        f"Line item {idx} math mismatch: {item.quantity} x {item.unit_price} = {expected_line}, but line_total = {item.line_total}"
                    )

            # Check delivery date
            if not item.expected_delivery_date:
                score -= 0.30
                notes.append(f"Line item {idx} missing expected delivery date")
            elif order.received_at:
                try:
                    recv_date = datetime.fromisoformat(
                        order.received_at.replace("Z", "+00:00")
                    ).date()
                    deliv_date = date.fromisoformat(item.expected_delivery_date)
                    if deliv_date < recv_date:
                        score -= 0.25
                        notes.append(
                            f"Line item {idx} delivery date {deliv_date} is before received date {recv_date}"
                        )
                except Exception:
                    pass

    # Normalize score range
    score = max(0.0, min(1.0, round(score, 2)))

    # Status assignment based on confidence threshold
    if score < 0.75:
        status = "needs_review"
    elif status == "needs_review" and score >= 0.75:
        # Keep needs_review if explicitly set by injection or duplicate
        pass
    else:
        status = "extracted"

    return score, status


def calculate_enquiry_confidence(enquiry: EnquiryPayload, notes: list[str]) -> float:
    """Calculate confidence score for enquiry:
    - 0.9+: product and intent are explicit
    - 0.75-0.89: one field is inferred (e.g. delivery date, product generalized)
    - below 0.75: multiple fields missing or high uncertainty (still saved as enquiry, with notes)
    """
    score = 1.0

    if not enquiry.product or enquiry.product.strip() == "" or enquiry.product.lower() in ("general", "unspecified"):
        score -= 0.20
        notes.append("Product description is missing or generic")

    if enquiry.enquiry_type == "general":
        score -= 0.10
        notes.append("Enquiry type could not be specifically categorized (defaulted to general)")

    if any("infer" in n.lower() or "guess" in n.lower() or "relative" in n.lower() for n in notes):
        score -= 0.15

    score = max(0.0, min(1.0, round(score, 2)))
    return score


