"""The owner/admin database URL for migrations, seeding scripts and live tests.

The owner password must never appear in code: it lives only in the git-ignored ``.env`` as
``ADMIN_DATABASE_URL`` (or ``OWNER_DATABASE_URL``). The running services never use it; they connect
with their least-privilege roles (DATABASE_URL, INVENTORY_DATABASE_URL).
"""

from __future__ import annotations

import os
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

DEFAULT_DATABASE = "supply_chain_management"


def _from_dotenv(*names: str) -> str:
    """Read a value from .env without exporting anything into os.environ (keeps test environments clean)."""
    try:
        from dotenv import dotenv_values
    except ImportError:
        return ""
    values = dotenv_values(Path(__file__).resolve().parents[2] / ".env")
    return next((str(values[n]) for n in names if values.get(n)), "")


def secret_setting(name: str) -> str:
    """A secret from the environment or the git-ignored .env (not exported); empty string if unset."""
    return (os.environ.get(name) or _from_dotenv(name)).strip()


def admin_database_url(database: str | None = DEFAULT_DATABASE, *, driver: str = "postgresql") -> str:
    """Owner URL pointed at ``database`` (None keeps the URL's own database), with ``driver`` as scheme."""
    names = ("ADMIN_DATABASE_URL", "OWNER_DATABASE_URL")
    url = (next((os.environ[n] for n in names if os.environ.get(n)), "") or _from_dotenv(*names)).strip()
    if not url:
        raise RuntimeError(
            "ADMIN_DATABASE_URL is not set. Put the owner-role URL in the git-ignored .env file; never commit it."
        )
    from src.data.m360_guard import assert_not_protected

    assert_not_protected(url, "the owner/admin (migrations, seeding, tests) connection")
    parts = urlsplit(url)
    path = f"/{database}" if database else parts.path
    assert_not_protected(urlunsplit((driver, parts.netloc, path, "", "")), "the owner/admin connection")
    return urlunsplit((driver, parts.netloc, path, parts.query or "sslmode=require", ""))
