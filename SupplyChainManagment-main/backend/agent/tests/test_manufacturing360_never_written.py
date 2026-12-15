"""The hard rule: the application never writes to the manufacturing360 database. One test per protection layer."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest

from src.config import Settings
from src.data import m360
from src.data.m360_guard import ProtectedDatabaseError, assert_not_protected, is_protected_url

ROOT = Path(__file__).resolve().parents[1]
M360_URL = "postgresql://m360_developer:secret@192.168.81.97:5432/manufacturing360"
NEON_URL = "postgresql://svc:secret@ep-x.us-east-2.aws.neon.tech/supply_chain_management?sslmode=require"


# ---------------------------------------------------------------- layer 1: what is protected
def test_protection_is_by_database_name_and_by_configured_host():
    assert is_protected_url(M360_URL) and is_protected_url(M360_URL.replace("manufacturing360", "MANUFACTURING360"))
    assert is_protected_url("postgresql://u:p@localhost/manufacturing360?sslmode=require")
    assert not is_protected_url(NEON_URL) and not is_protected_url("") and not is_protected_url(None)
    renamed = "postgresql://u:p@192.168.81.97:5432/team_copy"
    assert not is_protected_url(renamed)
    assert is_protected_url(renamed, manufacturing_url=renamed)  # protected once it is the configured mfg database
    assert not is_protected_url("postgresql://u:p@192.168.81.97:6000/team_copy", manufacturing_url=renamed)


def test_assert_not_protected_raises_with_a_helpful_message():
    assert assert_not_protected(NEON_URL, "x") == NEON_URL
    with pytest.raises(ProtectedDatabaseError, match="never writes to manufacturing360"):
        assert_not_protected(M360_URL, "the intake database pool")


# ---------------------------------------------------------------- layer 2: a wrong .env cannot reach the legacy paths
def test_a_legacy_url_pointing_at_manufacturing360_is_disabled_and_kept_for_the_readonly_sync():
    s = Settings(_env_file=None, database_url=M360_URL, inventory_database_url=M360_URL, manufacturing_database_url=None)
    assert not is_protected_url(s.database_url) and "manufacturing360" not in s.database_url  # unusable placeholder
    assert s.inventory_database_url is None and s.blocked_protected_settings == ["DATABASE_URL", "INVENTORY_DATABASE_URL"]
    assert s.manufacturing_database_url == M360_URL  # adopted so the read-only sync still works
    with pytest.raises(ValueError, match="never writes"):
        _ = s.effective_inventory_db_url


def test_normal_urls_are_left_alone():
    s = Settings(_env_file=None, database_url=NEON_URL, inventory_database_url=NEON_URL, manufacturing_database_url=M360_URL)
    assert s.database_url == NEON_URL and s.inventory_database_url == NEON_URL and s.blocked_protected_settings == []
    assert s.effective_manufacturing_db_url == M360_URL


# ---------------------------------------------------------------- layer 3: every connection point refuses it
def test_connection_pools_refuse_a_protected_database(monkeypatch):
    from src.mcp_servers import db_server, inventory_server

    monkeypatch.setattr(db_server, "_pool", None)
    monkeypatch.setattr(db_server.settings, "database_url", M360_URL)
    with pytest.raises(ProtectedDatabaseError):
        db_server.get_db_pool()
    monkeypatch.setattr(inventory_server, "_pool", None)
    monkeypatch.setattr(inventory_server.settings, "inventory_database_url", M360_URL)
    with pytest.raises(ProtectedDatabaseError):
        inventory_server.get_inv_pool()


def test_admin_url_helper_refuses_a_protected_database(monkeypatch):
    from src.platform import admin_db

    monkeypatch.setenv("ADMIN_DATABASE_URL", M360_URL)
    with pytest.raises(ProtectedDatabaseError):
        admin_db.admin_database_url(None)
    monkeypatch.setenv("ADMIN_DATABASE_URL", NEON_URL)
    with pytest.raises(ProtectedDatabaseError):
        admin_db.admin_database_url("manufacturing360")  # a safe host re-pointed at the protected database name
    assert admin_db.admin_database_url("supply_chain_management").startswith("postgresql://")


# ---------------------------------------------------------------- layer 4: the one allowed path fails closed
class _FakeCursor:
    def __init__(self, conn: _FakeConn) -> None:
        self.conn = conn

    def __enter__(self) -> _FakeCursor:
        return self

    def __exit__(self, *a: Any) -> None:
        return None

    def execute(self, sql: str) -> None:
        self.conn.executed.append(sql)
        self._last = sql

    def fetchone(self) -> dict[str, str]:
        return {"transaction_read_only": self.conn.read_only_setting}

    def fetchall(self) -> list[dict[str, Any]]:
        return []


class _FakeConn:
    def __init__(self, read_only_setting: str) -> None:
        self.read_only_setting = read_only_setting
        self.executed: list[str] = []
        self.read_only = False

    def __enter__(self) -> _FakeConn:
        return self

    def __exit__(self, *a: Any) -> None:
        return None

    def cursor(self, **kw: Any) -> _FakeCursor:
        return _FakeCursor(self)


def test_sync_refuses_to_run_on_a_session_that_is_not_read_only(monkeypatch):
    conn = _FakeConn("off")
    monkeypatch.setattr(m360.psycopg, "connect", lambda *a, **kw: conn)
    with pytest.raises(ProtectedDatabaseError, match="not read-only"):
        m360.fetch_raw(M360_URL)
    assert conn.executed == ["SHOW transaction_read_only"]  # nothing else was sent


def test_sync_sends_only_selects_on_a_read_only_session(monkeypatch):
    conn = _FakeConn("on")
    seen: dict[str, Any] = {}

    def fake_connect(url: str, **kw: Any) -> _FakeConn:
        seen.update(kw)
        return conn

    monkeypatch.setattr(m360.psycopg, "connect", fake_connect)
    raw = m360.fetch_raw(M360_URL)
    assert set(raw) == set(m360.RAW_QUERIES) and conn.read_only is True
    assert "default_transaction_read_only=on" in seen["options"]
    assert conn.executed[0] == "SHOW transaction_read_only"
    assert all(q.lower().startswith("select ") for q in conn.executed[1:]) and len(conn.executed) == 1 + len(m360.RAW_QUERIES)


@pytest.mark.parametrize("bad", [
    "INSERT INTO supply_chain.material VALUES (1)", "UPDATE production.plant SET plant_name='x'",
    "DELETE FROM engineering.product", "SELECT 1; DROP TABLE production.plant", "select * from t; select 2",
    "WITH x AS (DELETE FROM a RETURNING *) SELECT * FROM x", "TRUNCATE production.plant", "CALL do_something()",
    "SELECT * FROM t FOR UPDATE",
])
def test_only_a_single_plain_select_is_accepted(bad):
    with pytest.raises(ProtectedDatabaseError):
        m360._assert_select(bad)


def test_every_built_in_query_is_accepted():
    for sql in m360.RAW_QUERIES.values():
        m360._assert_select(sql)


# ---------------------------------------------------------------- layer 5: static scan of the whole code base
WRITE_SQL = re.compile(
    r"\b(insert\s+into|update|delete\s+from|alter\s+table|create\s+(?:or\s+replace\s+)?(?:table|view|function|index|schema)"
    r"|drop\s+(?:table|view|schema|index)|truncate(?:\s+table)?|grant\s+\w+(?:\s*,\s*\w+)*\s+on\s+(?:table|schema))\s+(?:only\s+)?"
    r"(?:engineering|supply_chain|production|quality|maintenance|workforce|cost_digital_twin)\b",
    re.I,
)


def test_no_source_file_contains_write_sql_against_a_manufacturing360_schema():
    offenders = []
    for folder in ("src", "scripts", "migrations"):
        for path in (ROOT / folder).rglob("*"):
            if path.suffix in (".py", ".sql") and path.is_file():
                for n, line in enumerate(path.read_text(encoding="utf-8", errors="ignore").splitlines(), start=1):
                    if WRITE_SQL.search(line):
                        offenders.append(f"{path.relative_to(ROOT)}:{n}: {line.strip()[:90]}")
    assert offenders == []


def test_only_the_readonly_sync_ever_asks_for_the_manufacturing360_url():
    users = []
    for path in (ROOT / "src").rglob("*.py"):
        text = path.read_text(encoding="utf-8", errors="ignore")
        if "effective_manufacturing_db_url" in text and path.name not in ("config.py", "m360.py"):
            users.append(str(path.relative_to(ROOT)))
    assert users == []


def test_the_static_scan_would_catch_a_violation():
    assert WRITE_SQL.search("cur.execute('UPDATE production.plant SET plant_name = 1')")
    assert WRITE_SQL.search("INSERT INTO supply_chain.material (a) VALUES (1)")
    assert not WRITE_SQL.search("SELECT * FROM production.plant") and not WRITE_SQL.search("UPDATE scm.inventory_stock SET a=1")
