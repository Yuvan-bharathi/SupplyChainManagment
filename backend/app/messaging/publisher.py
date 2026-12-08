"""Cloud-neutral MessagePublisher interface and Google Cloud Pub/Sub adapter."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
import os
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
    """Thread-safe in-memory fake/test MessagePublisher."""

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
        msg_id = f"mem-{uuid.uuid4().hex[:12]}"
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


class PubSubMessagePublisher:
    """Google Cloud Pub/Sub implementation of MessagePublisher using ADC."""

    def __init__(
        self,
        project_id: str,
        *,
        client: Optional[Any] = None,
        timeout_seconds: float = 10.0,
    ) -> None:
        if not project_id or not project_id.strip():
            raise ValueError("project_id is required for PubSubMessagePublisher.")
        self.project_id = project_id.strip()
        self.timeout_seconds = timeout_seconds
        if client is not None:
            self._client = client
        else:
            from google.cloud import pubsub_v1  # lazy import keeps core decoupled when unused

            self._client = pubsub_v1.PublisherClient()

    def topic_path(self, topic: str) -> str:
        if topic.startswith("projects/"):
            return topic
        return f"projects/{self.project_id}/topics/{topic.strip()}"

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
        full_topic = self.topic_path(topic)
        data = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
        attrs = {str(k): str(v) for k, v in (attributes or {}).items()}
        try:
            kwargs: Dict[str, Any] = dict(attrs)
            if ordering_key:
                future = self._client.publish(full_topic, data, ordering_key=ordering_key, **kwargs)
            else:
                future = self._client.publish(full_topic, data, **kwargs)
            return str(future.result(timeout=self.timeout_seconds))
        except Exception as exc:
            raise PublishError(f"Failed to publish message to '{full_topic}': {exc}") from exc


def build_message_publisher_from_env() -> MessagePublisher:
    backend = os.environ.get("MESSAGE_PUBLISHER_BACKEND", "memory").strip().lower()
    if backend == "pubsub":
        project_id = os.environ.get("GCP_PROJECT_ID", "").strip()
        return PubSubMessagePublisher(project_id=project_id)
    return InMemoryMessagePublisher()
