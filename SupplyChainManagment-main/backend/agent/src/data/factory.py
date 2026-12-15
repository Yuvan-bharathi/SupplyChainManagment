"""Select repository implementations. ``DATA_BACKEND=postgres`` (default) keeps today's behaviour for every repository;
``hybrid`` implementations (Redis / manufacturing360) are registered here as they are built."""

from __future__ import annotations

from typing import Any

from src.config import get_settings
from src.data.ports import WorkerStateRepository

_worker_state: WorkerStateRepository | None = None


def get_worker_state_repo() -> WorkerStateRepository:
    global _worker_state
    if _worker_state is None:
        backend = get_settings().data_backend
        if backend == "postgres":
            from src.data.postgres_worker_state import PostgresWorkerStateRepository

            _worker_state = PostgresWorkerStateRepository()
        else:  # hybrid: worker bookkeeping lives in Redis
            from src.data.redis_worker_state import RedisWorkerStateRepository

            _worker_state = RedisWorkerStateRepository()
    return _worker_state


_agent_calls: Any | None = None


def get_agent_call_repo() -> Any:
    """Agent-call log. Redis only: the Postgres path stays inline at the call sites until the migration is finished."""
    global _agent_calls
    if _agent_calls is None:
        from src.data.redis_agent_calls import RedisAgentCallRepository

        _agent_calls = RedisAgentCallRepository()
    return _agent_calls


def set_agent_call_repo(repo: Any | None) -> None:
    """Override the repository (tests)."""
    global _agent_calls
    _agent_calls = repo


_outbox: Any | None = None
_domain_events: Any | None = None


def get_outbox() -> Any:
    """Order-event outbox (Redis)."""
    global _outbox
    if _outbox is None:
        from src.data.redis_outbox import RedisOutbox

        _outbox = RedisOutbox()
    return _outbox


def get_domain_events() -> Any:
    """Domain-event log (Redis)."""
    global _domain_events
    if _domain_events is None:
        from src.data.redis_events import RedisDomainEvents

        _domain_events = RedisDomainEvents()
    return _domain_events


_orders: Any | None = None
_runs: Any | None = None
_inventory: Any | None = None
_planning: Any | None = None
_transport: Any | None = None
_date_proposals: Any | None = None
_docs: dict[str, Any] = {}


def get_order_store() -> Any:
    """Orders, items, processed emails and enquiries (Redis)."""
    global _orders
    if _orders is None:
        from src.data.redis_orders import RedisOrderStore

        _orders = RedisOrderStore()
    return _orders


def get_run_store() -> Any:
    """Orchestration runs and inventory lots (Redis)."""
    global _runs
    if _runs is None:
        from src.data.redis_runs import RedisRunStore

        _runs = RedisRunStore()
    return _runs


def get_inventory_store() -> Any:
    """Inventory plans, check runs, stock overlay and reservations (Redis)."""
    global _inventory
    if _inventory is None:
        from src.data.redis_inventory import RedisInventoryStore

        _inventory = RedisInventoryStore()
    return _inventory


def get_planning_store() -> Any:
    """Planning results and tentative capacity holds (Redis)."""
    global _planning
    if _planning is None:
        from src.data.redis_planning import RedisPlanningStore

        _planning = RedisPlanningStore()
    return _planning


def get_transport_store() -> Any:
    """Transport plans (Redis)."""
    global _transport
    if _transport is None:
        from src.data.redis_transport import RedisTransportStore

        _transport = RedisTransportStore()
    return _transport


def get_doc_store(name: str) -> Any:
    """Generic Redis document store for a simple agent-owned table (see ``src.data.redis_docs``)."""
    if name not in _docs:
        from src.data.redis_docs import DocStore

        indexes = {"rfq_recommendations": ("order_id", "request_id"), "risk_alerts": ("status", "order_id"),
                   "quotes": ("enquiry_id", "status"), "communication_drafts": ("order_id", "status", "dedupe_key"),
                   "documents": ("order_id", "entity_id"), "supplier_updates": ("status", "supplier_id"),
                   "order_change_requests": ("order_id", "status"), "copilot_queries": (), "simulation_runs": (),
                   "agent_feedback": ("agent", "entity_id"),
                   "allocation_conflicts": ("status", "plant_id", "orderset_hash"),
                   "allocation_proposals": ("status", "conflict_id"),
                   "allocation_events": ("proposal_id", "order_id", "event_type")}.get(name, ())
        _docs[name] = DocStore(name, indexes)
    return _docs[name]


def get_date_proposal_store() -> Any:
    """Delivery-date proposals (Redis)."""
    global _date_proposals
    if _date_proposals is None:
        from src.data.redis_date_proposals import RedisDateProposalStore

        _date_proposals = RedisDateProposalStore()
    return _date_proposals


def reset_data_singletons() -> None:
    """Drop cached repositories (tests)."""
    global _outbox, _domain_events, _agent_calls, _orders, _runs, _inventory, _planning, _transport, _date_proposals
    _outbox = _domain_events = _agent_calls = _orders = _runs = _inventory = _planning = _transport = _date_proposals = None
    _docs.clear()


def set_worker_state_repo(repo: WorkerStateRepository | None) -> None:
    """Override the repository (tests)."""
    global _worker_state
    _worker_state = repo
