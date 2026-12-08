from __future__ import annotations

import json
import os
import uuid
import pytest

from app.extraction import (
    ExtractionJobMessage,
    InMemoryExtractionStateStore,
    LocalDocumentExtractor,
    PoExtractionWorker,
)
from app.messaging import PubSubMessagePublisher
from app.storage import InMemoryDocumentStorage


@pytest.mark.skipif(
    os.environ.get("RUN_LIVE_PUBSUB_TEST") != "1",
    reason="Opt-in live Pub/Sub integration test (set RUN_LIVE_PUBSUB_TEST=1).",
)
def test_live_pubsub_publish_pull_idempotent_ack_and_empty_cleanup() -> None:
    from google.cloud import pubsub_v1

    project_id = os.environ.get("GCP_PROJECT_ID", "supplychainmanagment-517007")
    topic = os.environ.get("PUBSUB_TOPIC_PO_EXTRACTION", "po-extraction-requested")
    subscription = os.environ.get("PUBSUB_SUBSCRIPTION_PO_EXTRACTION", "po-extraction-worker-sub")

    doc_id = f"STAGE34C-{uuid.uuid4().hex[:10]}"
    corr_id = f"corr-{uuid.uuid4().hex[:8]}"

    # Seed synthetic document in InMemoryDocumentStorage so worker exercises extraction without touching GCS/Neon
    storage = InMemoryDocumentStorage()
    po_bytes = json.dumps(
        {
            "po_number": f"PO-{doc_id}",
            "customer_name": "PubSub Smoke Customer",
            "items": [{"product": "Gear Assembly", "quantity": 12}],
        }
    ).encode("utf-8")
    meta = storage.put("T001", doc_id, "smoke.json", po_bytes, "application/json")

    publisher = PubSubMessagePublisher(project_id=project_id)
    payload = {
        "document_id": doc_id,
        "tenant_id": "T001",
        "plant_id": "P01",
        "object_key": meta.object_key,
        "sha256": meta.sha256,
        "attempt": 1,
        "correlation_id": corr_id,
    }
    msg_id = publisher.publish(
        topic,
        payload,
        attributes={"tenant_id": "T001", "document_id": doc_id, "correlation_id": corr_id},
    )
    assert msg_id

    subscriber = pubsub_v1.SubscriberClient()
    sub_path = subscriber.subscription_path(project_id, subscription)

    matched_ack_id = None
    matched_msg = None
    other_ack_ids = []

    try:
        # Pull up to 5 times briefly in case of Pub/Sub delivery propagation delay
        for _ in range(5):
            resp = subscriber.pull(
                request={"subscription": sub_path, "max_messages": 5},
                timeout=10.0,
            )
            for received in resp.received_messages:
                body = json.loads(received.message.data.decode("utf-8"))
                if body.get("document_id") == doc_id:
                    matched_ack_id = received.ack_id
                    matched_msg = received.message
                else:
                    other_ack_ids.append(received.ack_id)
            if matched_msg is not None:
                break

        assert matched_msg is not None, f"Did not receive published message {doc_id} from {sub_path}"
        assert matched_msg.attributes.get("tenant_id") == "T001"
        assert matched_msg.attributes.get("document_id") == doc_id
        parsed = json.loads(matched_msg.data.decode("utf-8"))
        assert parsed["sha256"] == meta.sha256

        worker = PoExtractionWorker(
            storage=storage,
            extractor=LocalDocumentExtractor(),
            state_store=InMemoryExtractionStateStore(),
        )
        job = ExtractionJobMessage(**parsed)
        first = worker.process_message(job)
        assert first.status == "EXTRACTED"
        assert first.ack is True

        # Simulate duplicate delivery -> idempotent skip
        dup = worker.process_message(job)
        assert dup.ack is True
        assert dup.duplicate_skipped is True
        assert dup.extraction_id == first.extraction_id
    finally:
        if matched_ack_id:
            subscriber.acknowledge(request={"subscription": sub_path, "ack_ids": [matched_ack_id]})
        if other_ack_ids:
            # Return any unrelated messages immediately
            subscriber.modify_ack_deadline(
                request={"subscription": sub_path, "ack_ids": other_ack_ids, "ack_deadline_seconds": 0}
            )
        subscriber.close()

    # Confirm 0 leftover messages
    verify_sub = pubsub_v1.SubscriberClient()
    try:
        after = verify_sub.pull(
            request={"subscription": sub_path, "max_messages": 5, "return_immediately": True},
            timeout=5.0,
        )
        assert len(after.received_messages) == 0
    finally:
        verify_sub.close()
