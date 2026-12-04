"""Test-only stand-in for supplier quotes, which in operation arrive via the intake agent."""

from __future__ import annotations

from typing import List

from app.data.data_store import RelationalDataStore, TransactionActor


def receive_quotes(store: RelationalDataStore, rfq_id: str, limit: int = 2) -> List[dict]:
    rfq = store.rfqs_by_id[rfq_id]
    invites = store.rfq_suppliers_by_rfq_id[rfq_id][:limit]
    rows = []
    for index, invite in enumerate(invites):
        quote_id = f"QT-T{rfq_id[-6:]}-{index}"
        price = 500 + index * 10
        rows.append(
            {
                "quote_id": quote_id,
                "rfq_id": rfq_id,
                "supplier_id": invite["supplier_id"],
                "price": str(price),
                "currency_code": "INR",
                "lead_time": str(6 - index),
                "freight": "2.0",
                "duty_tax": "0.0",
                "landed_cost": str(price + 2),
                "payment_terms": "Net 30",
                "valid_until": rfq["deadline"],
                "is_selected": "False",
                "tenant_id": rfq["tenant_id"],
                "plant_id": rfq["plant_id"],
                "created_at": rfq["created_at"],
                "updated_at": rfq["created_at"],
            }
        )

    def _tx(tx):
        for row in rows:
            tx.upsert("supplier_quotes", row, None)

        def _after():
            store.quotes_by_rfq_id[rfq_id] = list(rows)

        tx.on_after_commit(_after)

    actor = TransactionActor(tenant_id=rfq["tenant_id"], plant_id=rfq["plant_id"], user_id="SYSTEM", role="system_seed")
    store.run_transaction(actor, "TEST_RECEIVE_QUOTES", _tx)
    return rows
