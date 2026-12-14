"""Structured JSON logging with correlation IDs and PII redaction."""

import json
import logging
import sys
from contextvars import ContextVar
from datetime import datetime, timezone
from typing import Any

# Context variable for per-email / per-operation correlation ID
correlation_id_ctx: ContextVar[str] = ContextVar("correlation_id", default="system")


import re

SECRET_PATTERNS = [
    re.compile(r"(?i)(x-domo-developer-token['\":\s=]+)([^\s,'\"]+)", re.IGNORECASE),
    re.compile(r"(?i)(bearer\s+)([A-Za-z0-9_\-\.]{15,})", re.IGNORECASE),
    re.compile(r"(?i)(token['\":\s=]+)([A-Za-z0-9_\-\.]{20,})", re.IGNORECASE),
]


def mask_secrets(val: Any) -> Any:
    """Recursively scrub secrets and developer tokens from strings, dicts, and lists."""
    if isinstance(val, str):
        cleaned = val
        for pat in SECRET_PATTERNS:
            cleaned = pat.sub(r"\1[REDACTED_TOKEN]", cleaned)
        return cleaned
    elif isinstance(val, dict):
        return {k: mask_secrets(v) for k, v in val.items()}
    elif isinstance(val, list):
        return [mask_secrets(v) for v in val]
    return val


class JSONFormatter(logging.Formatter):
    """Custom JSON formatter producing structured log entries with token redaction."""

    def format(self, record: logging.LogRecord) -> str:
        raw_msg = record.getMessage()
        sanitized_msg = mask_secrets(raw_msg)
        
        log_entry: dict[str, Any] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": sanitized_msg,
            "correlation_id": getattr(record, "correlation_id", correlation_id_ctx.get()),
        }

        # Structured metadata passed in extra
        if hasattr(record, "message_id"):
            log_entry["message_id"] = record.message_id
        if hasattr(record, "order_id"):
            log_entry["order_id"] = record.order_id
        if hasattr(record, "tool_name"):
            log_entry["tool_name"] = record.tool_name
        if hasattr(record, "tool_args_summary"):
            log_entry["tool_args_summary"] = mask_secrets(record.tool_args_summary)
        if hasattr(record, "status"):
            log_entry["status"] = record.status

        if record.exc_info:
            log_entry["exception"] = mask_secrets(self.formatException(record.exc_info))

        return json.dumps(log_entry)


def setup_logger(name: str = "order_agent", level: int = logging.INFO) -> logging.Logger:
    """Set up and return the application logger writing to stderr."""
    logger = logging.getLogger(name)
    logger.setLevel(level)

    # Prevent duplicate handlers on re-initialization
    if not logger.handlers:
        handler = logging.StreamHandler(sys.stderr)
        handler.setFormatter(JSONFormatter())
        logger.addHandler(handler)

    logger.propagate = False
    return logger


def redact_pii(text: str | None) -> str | None:
    """Helper to redact sensitive data such as tax IDs and raw email body contents."""
    if not text:
        return text
    # In logs, display only length and non-PII token
    return f"[REDACTED len={len(text)}]"
