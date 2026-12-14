"""Self-hosted MessagePublisher interface and in-process queue adapter.

Zero cloud SDK dependencies. The relational outbox remains the durable
source of pending extraction work; this adapter dispatches notifications
in-process for background workers.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import threading
from typing import Any, Dict, List, Optional, Protocol, runtime_checkable
import uuid


class PublishError(RuntimeError):
    """Raised when publishing a message to the broker fails."""


@dataclass(frozen=True)
class PublishedMessage:
    message_id: str
    topic: str
    payload: Dict[str, Any]
    attributes: Dict[str, str] = field(default_factory=dict)
    ordering_key: Optional[str] = None
    published_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


@runtime_checkable
class MessagePublisher(Protocol):
    def publish(
        self,
        topic: str,
        payload: Dict[str, Any],
        *,
        attributes: Optional[Dict[str, str]] = None,
        ordering_key: Optional[str] = None,
    ) -> str: ...


class InMemoryMessagePublisher:
    """Thread-safe in-process MessagePublisher."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.messages: List[PublishedMessage] = []

    def publish(
        self,
        topic: str,
        payload: Dict[str, Any],
        *,
        attributes: Optional[Dict[str, str]] = None,
        ordering_key: Optional[str] = None,
    ) -> str:
        if not topic or not topic.strip():
            raise PublishError("topic must be non-empty.")
        msg_id = f"local-{uuid.uuid4().hex[:12]}"
        attrs = {str(k): str(v) for k, v in (attributes or {}).items()}
        with self._lock:
            self.messages.append(
                PublishedMessage(
                    message_id=msg_id,
                    topic=topic.strip(),
                    payload=dict(payload),
                    attributes=attrs,
                    ordering_key=ordering_key,
                )
            )
        return msg_id
