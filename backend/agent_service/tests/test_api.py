"""Test FastAPI inventory check endpoint."""

from fastapi.testclient import TestClient
from src.api import app

client = TestClient(app)


def test_health_endpoint():
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "service": "inventory-agent"}


def test_api_check_inventory_dry_run_no_llm():
    payload = {
        "request_id": "REQ-API-TEST-001",
        "order_id": "SO-SCEN-01",
        "source": "dataset",
        "plant_id": "P01",
        "dry_run": True,
        "no_llm": True
    }
    response = client.post("/v1/inventory/check", json=payload)
    assert response.status_code == 200
    data = response.json()
    assert data["order_id"] == "SO-SCEN-01"
    assert data["overall_route"] == "stock_available"
    assert len(data["items"]) == 1
    assert data["items"][0]["fg"]["reserved_qty"] == 5000.0


def test_api_validation_error_on_invalid_plant():
    payload = {
        "request_id": "REQ-API-TEST-BAD",
        "order_id": "SO-SCEN-01",
        "source": "dataset",
        "plant_id": "P99"  # invalid plant
    }
    response = client.post("/v1/inventory/check", json=payload)
    assert response.status_code == 422
