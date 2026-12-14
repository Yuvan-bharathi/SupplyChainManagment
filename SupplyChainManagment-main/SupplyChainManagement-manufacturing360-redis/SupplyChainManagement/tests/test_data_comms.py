"""Offline tests: customer drafts and the learning loop on Redis (acknowledgement, delivery promise, send, reject, feedback)."""

from __future__ import annotations

import pytest
from hybrid_world import build_world, item, save_order, tear_down_world

from src.agents.communications import agent as comms
from src.data import factory
from src.orchestrator import consumer
from src.orchestrator.date_proposal import confirm_order_date_proposal
from src.platform.errors import AppError
from src.services import feedback


@pytest.fixture
def world(monkeypatch):
    build_world(monkeypatch)
    monkeypatch.setenv("MAIL_FROM_ADDRESS", "sales@ours.example")
    sent: list[dict] = []
    monkeypatch.setattr(comms, "_smtp_send", lambda msg: sent.append({"to": msg["To"], "subject": msg["Subject"],
                                                                        "body": msg.get_content(), "in_reply_to": msg["In-Reply-To"]}))
    yield sent
    tear_down_world()


def _drafts(order: str, kind: str | None = None) -> list[dict]:
    rows = factory.get_doc_store("communication_drafts").by_index("order_id", order)
    return [r for r in rows if kind is None or r["kind"] == kind]


def _process(order: str) -> None:
    consumer.drain_once(no_llm=True)


def test_an_order_acknowledgement_draft_is_created_once_for_an_email_order(world):
    oid = save_order("<ack@x>", [item("SKU-001", 100)])
    _process(oid)
    stats = comms.run_comms_cycle()
    assert stats["drafted"] == 1 and stats["skipped"] == 0
    (d,) = _drafts(oid, "order_acknowledgement")
    assert d["status"] == "pending_review" and d["to_address"].endswith("buyer@acme.example>") or "buyer@acme.example" in d["to_address"]
    assert d["in_reply_to"] == "<ack@x>" and "Widget" in d["body_text"] and oid in d["subject"]
    assert d["audience"] == "customer" and d["generator"] == "template"
    assert comms.run_comms_cycle()["drafted"] == 0  # the cursor moved on; nothing is drafted twice
    assert comms.draft_order_acknowledgement(oid)["draft_id"] == d["draft_id"]  # dedupe key ack:<order>
    assert "draft.created" in [e["event_type"] for e in factory.get_domain_events().scan(order_id=oid)]


def test_confirming_the_date_drafts_a_promise_that_labels_the_synthetic_estimate(world):
    oid = save_order("<prom@x>", [item("SKU-001", 100)])
    _process(oid)
    comms.run_comms_cycle()
    confirm_order_date_proposal(oid, "planner.a")
    assert comms.run_comms_cycle()["drafted"] == 1
    (d,) = _drafts(oid, "delivery_promise")
    assert "will be delivered in full by" in d["body_text"] and "simulated (demonstration) shipment history" in d["body_text"]
    assert d["facts"]["synthetic_estimate"] is True and d["related_id"].startswith("DP-")


def test_drafting_a_promise_before_confirmation_is_refused(world):
    oid = save_order("<early@x>", [item("SKU-001", 10)])
    _process(oid)
    with pytest.raises(AppError, match="no confirmed delivery date"):
        comms.draft_delivery_promise(oid)


def test_sending_a_draft_with_an_edit_records_feedback_and_emits_events(world):
    sent = world
    oid = save_order("<send@x>", [item("SKU-001", 100)])
    _process(oid)
    comms.run_comms_cycle()
    (d,) = _drafts(oid, "order_acknowledgement")
    out = comms.send_draft(draft_id=d["draft_id"], actor="csr.a", subject=None, body=d["body_text"] + "\n\nP.S. thanks!")
    assert out["status"] == "sent" and out["sent_at"] and out["reviewed_by"] == "csr.a"
    assert sent[0]["to"] == d["to_address"] and "P.S. thanks!" in sent[0]["body"] and sent[0]["in_reply_to"] == "<send@x>"
    assert "draft.sent" in [e["event_type"] for e in factory.get_domain_events().scan(order_id=oid)]
    assert comms.send_draft(draft_id=d["draft_id"], actor="csr.a", subject=None, body=None)["status"] == "sent"  # idempotent
    assert len(sent) == 1
    fb = factory.get_doc_store("agent_feedback").all()
    assert len(fb) == 1 and fb[0]["feedback_type"] == "draft_edit" and fb[0]["agreed"] is False


def test_failed_smtp_keeps_the_draft_for_a_retry(world, monkeypatch):
    oid = save_order("<fail@x>", [item("SKU-001", 100)])
    _process(oid)
    comms.run_comms_cycle()
    (d,) = _drafts(oid, "order_acknowledgement")
    monkeypatch.setattr(comms, "_smtp_send", lambda msg: (_ for _ in ()).throw(OSError("connection refused")))
    with pytest.raises(AppError, match="could not be sent"):
        comms.send_draft(draft_id=d["draft_id"], actor="csr.a", subject=None, body=None)
    stored = factory.get_doc_store("communication_drafts").get(d["draft_id"])
    assert stored["status"] == "failed" and "connection refused" in stored["send_error"]


def test_rejecting_a_draft_records_the_reason(world):
    oid = save_order("<rejd@x>", [item("SKU-001", 100)])
    _process(oid)
    comms.run_comms_cycle()
    (d,) = _drafts(oid, "order_acknowledgement")
    assert comms.reject_draft(draft_id=d["draft_id"], actor="csr.b", reason="wrong tone") == {"draft_id": d["draft_id"], "status": "rejected"}
    assert factory.get_doc_store("communication_drafts").get(d["draft_id"])["status"] == "rejected"
    with pytest.raises(AppError, match="cannot be rejected"):
        comms.reject_draft(draft_id=d["draft_id"], actor="csr.b", reason="again")
    assert "draft.rejected" in [e["event_type"] for e in factory.get_domain_events().scan(order_id=oid)]


def test_feedback_learning_loop_ranks_similar_corrections(world):
    rec = feedback.FeedbackRecord(agent="intake", feedback_type="field_correction", entity_type="order", entity_id="SO-1",
                                  actor="u1", field_name="client_name", agent_value="ACME", human_value="Acme Pvt Ltd",
                                  agreed=False, agent_confidence=0.9, context={"input_text": "purchase order from acme widgets"})
    feedback.record_feedback(rec)
    feedback.record_feedback(feedback.FeedbackRecord(agent="intake", feedback_type="field_correction", entity_type="order",
                                                     entity_id="SO-2", actor="u1", field_name="client_name", agent_value=1, human_value=1, agent_confidence=0.2,
                                                     context={"input_text": "unrelated"}))
    ex = feedback.few_shot_examples("intake", "please supply acme widgets", k=3)
    assert len(ex) == 1 and ex[0]["human_value"] == "Acme Pvt Ltd"  # only disagreements, only similar
    rep = feedback.disagreement_report(30)
    assert rep[0]["agent"] == "intake" and rep[0]["total"] == 2 and rep[0]["disagreements"] == 1 and rep[0]["disagreement_pct"] == 50.0
    cal = feedback.calibration_report("intake", 30)
    assert [(c["n"], c["acceptance_rate"]) for c in cal] == [(1, 1.0), (1, 0.0)]
    assert "feedback.recorded" in [e["event_type"] for e in factory.get_domain_events().scan()]
