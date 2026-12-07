"""Tests for UAT real-time orchestration progress streaming, SSE endpoint, and dashboard."""

from __future__ import annotations

from unittest.mock import patch

from fastapi.testclient import TestClient

from src import api
from src.orchestrator.progress import build_pipeline_steps, emit_progress, subscribe_progress, unsubscribe_progress


def test_inprocess_progress_pubsub_and_pipeline_steps():
    q = subscribe_progress()
    try:
        emit_progress(
            event="stage_started",
            order_id="SO-UAT-1",
            run_id="ORCH-UAT-1",
            stage="rfq",
            status="running",
            message="Running RFQ",
        )
        msg = q.get_nowait()
        assert msg["event"] == "stage_started"
        assert msg["order_id"] == "SO-UAT-1"
        assert msg["stage"] == "rfq"
    finally:
        unsubscribe_progress(q)

    run_row = {
        "run_id": "ORCH-UAT-1",
        "order_id": "SO-UAT-1",
        "state": "pending_other_agents",
        "failed_stage": None,
        "inventory_result": {"lots": [{"lot_id": "L1", "source": "S5_purchase", "status": "shortfall"}]},
    }
    calls = [
        {"call_id": 1, "agent": "inventory", "request": {}, "status": "ok", "duration_ms": 1200},
        {"call_id": 2, "agent": "rfq", "request": {}, "status": "proposed", "duration_ms": 950},
    ]
    steps = {
        s["step"]: s
        for s in build_pipeline_steps(
            run_row,
            calls,
            [{"event_type": "order_created", "status": "processing"}],
            None,
            intake_worker={"phase": "extracting_email", "current_uid": "190", "current_subject": "PO-2026-1045"},
        )
    }
    assert steps["email_intake"]["status"] == "running"
    assert "190" in (steps["email_intake"]["detail"] or "")
    assert steps["email_outbox"]["status"] == "running"
    assert steps["inventory"]["status"] == "done"
    assert steps["inventory"]["duration_ms"] == 1200
    assert steps["planner_approval"]["status"] == "skipped"
    assert steps["rfq"]["status"] == "done"
    assert steps["transport_estimate"]["status"] == "running"
    assert steps["date_proposal"]["status"] == "pending"


def test_api_uat_runs_stream_and_dashboard_html():
    fake_snap = {
        "ts": "2026-12-02T12:00:00+00:00",
        "filter_order_id": "SO-UAT-99",
        "focus_order_id": "SO-UAT-99",
        "worker": {"alive": True, "status": "running", "service_name": "orchestrator", "heartbeat_age_s": 2.1, "pending_events": 0, "processing_events": 0},
        "pipeline_steps": [{"step": "date_proposal", "label": "Date Proposal", "status": "done", "duration_ms": None, "detail": "ready_for_review"}],
        "focus_run": {"run_id": "ORCH-99", "order_id": "SO-UAT-99", "state": "ready_for_review", "lots_count": 1, "updated_at": "2026-12-02T12:00:00"},
        "runs": [{"run_id": "ORCH-99", "order_id": "SO-UAT-99", "state": "ready_for_review", "plant_id": "P01", "lots_count": 1, "updated_at": "2026-12-02T12:00:00"}],
        "agent_calls": [],
        "date_proposal": {"proposal_id": "DP-99", "status": "ready_for_review", "complete_delivery_date": "2026-12-05"},
        "events": [{"event_id": 1, "order_id": "SO-UAT-99", "status": "done"}],
    }
    with (
        patch("src.api.fetch_uat_snapshot", return_value=fake_snap),
        patch("src.orchestrator.progress.fetch_uat_snapshot", return_value=fake_snap),
    ):
        client = TestClient(api.app, raise_server_exceptions=True)

        r_html = client.get("/uat")
        assert r_html.status_code == 200
        assert "EventSource" in r_html.text
        assert "/v1/orchestration/stream" in r_html.text

        r_runs = client.get("/v1/orchestration/runs?order_id=SO-UAT-99")
        assert r_runs.status_code == 200
        assert r_runs.json()["worker"]["alive"] is True

        with client.stream("GET", "/v1/orchestration/stream?order_id=SO-UAT-99&stop_on_terminal=true") as resp:
            assert resp.status_code == 200
            body = "".join(resp.iter_text())
            assert "event: snapshot" in body
            assert "event: done" in body
            assert "SO-UAT-99" in body
