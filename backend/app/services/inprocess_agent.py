"""In-process ASGI loader for the migrated ``backend/agent_service`` FastAPI app."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Optional, Tuple

import httpx
from dotenv import dotenv_values
from fastapi import FastAPI

_DB_ENV_KEYS = frozenset({"DATABASE_URL", "INVENTORY_DATABASE_URL"})


def _agent_service_dir() -> Path:
    return Path(__file__).resolve().parents[2] / "agent_service"


def should_use_inprocess_agent() -> bool:
    """True when the migrated agent_service exists and in-process mode is enabled."""
    flag = os.environ.get("AGENT_INPROCESS", "true").strip().lower()
    if flag in {"0", "false", "no", "off"}:
        return False
    return (_agent_service_dir() / "src" / "api.py").is_file()


def _prepare_agent_env(local_qa_mode: bool) -> bool:
    """Prepares environment variables for the in-process agent service.

    Returns False if the agent database URL is missing or unsafe in LOCAL_QA_MODE.
    """
    agent_dir = _agent_service_dir()
    agent_env_path = agent_dir / ".env"
    if agent_env_path.is_file():
        for key, val in dotenv_values(agent_env_path).items():
            if not key or val is None or key in _DB_ENV_KEYS:
                continue
            os.environ.setdefault(key, val)

    inv_url = os.environ.get("INVENTORY_DATABASE_URL", "").strip()
    if local_qa_mode:
        if not inv_url:
            return False
        if "neon.tech" in inv_url.lower():
            raise RuntimeError(
                "INVENTORY_DATABASE_URL cannot point to neon.tech when LOCAL_QA_MODE=true."
            )
        # Ensure agent_service's Pydantic Settings does not fall back to Neon in .env.
        os.environ["DATABASE_URL"] = inv_url
    elif not inv_url and not os.environ.get("DATABASE_URL", "").strip():
        return False

    secret = os.environ.get("AGENT_API_JWT_SECRET", "").strip()
    if secret:
        os.environ.setdefault("AUTH_MODE", "hs256")
        os.environ.setdefault("AUTH_JWT_SECRET", secret)
        os.environ.setdefault(
            "AUTH_AUDIENCE",
            os.environ.get("AGENT_API_AUDIENCE", "scm-agent-api").strip() or "scm-agent-api",
        )
        os.environ.setdefault("APP_ENV", "local" if local_qa_mode else os.environ.get("APP_ENV", "local"))
    return True


def load_inprocess_agent(local_qa_mode: bool) -> Optional[Tuple[FastAPI, httpx.ASGITransport]]:
    """Loads ``agent_service/src/api.py`` and returns ``(agent_app, ASGITransport)``."""
    if not should_use_inprocess_agent():
        return None
    if not _prepare_agent_env(local_qa_mode):
        return None

    agent_dir_str = str(_agent_service_dir())
    if agent_dir_str not in sys.path:
        sys.path.insert(0, agent_dir_str)

    from src.api import app as agent_app

    return agent_app, httpx.ASGITransport(app=agent_app)
