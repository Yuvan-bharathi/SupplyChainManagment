"""Hard rule: the application never writes to the team's ``manufacturing360`` database.

This module is the single definition of "protected database" and has no imports from the rest of the project, so every layer can use
it. Protection is by database name and, when MANUFACTURING_DATABASE_URL is set, also by host + port + database of that URL.
The only code allowed to connect to a protected database is ``src.data.m360.fetch_raw``, which opens a read-only session and
verifies it before running a single SELECT (see that module). Everything else - the legacy Postgres code paths, migrations,
scripts, pools - is refused here, so a wrong ``DATABASE_URL`` in ``.env`` can never lead to a write.
"""

from __future__ import annotations

from urllib.parse import urlsplit

PROTECTED_DB_NAMES = frozenset({"manufacturing360"})


class ProtectedDatabaseError(RuntimeError):
    """Raised when code tries to open a (writable) connection to a protected database."""


def _parts(url: str) -> tuple[str, int, str]:
    p = urlsplit(url.strip())
    return (p.hostname or "").lower(), p.port or 5432, p.path.lstrip("/").split("?")[0].lower()


def is_protected_url(url: str | None, manufacturing_url: str | None = None) -> bool:
    """True when ``url`` points at manufacturing360 (by database name, or same host/port/database as the configured URL)."""
    if not url or not url.strip():
        return False
    try:
        host, port, db = _parts(url)
    except ValueError:
        return False
    if db in PROTECTED_DB_NAMES:
        return True
    if manufacturing_url and manufacturing_url.strip():
        try:
            return (host, port, db) == _parts(manufacturing_url) and bool(host)
        except ValueError:
            return False
    return False


def assert_not_protected(url: str | None, purpose: str, manufacturing_url: str | None = None) -> str:
    """Return ``url`` unchanged, or raise ProtectedDatabaseError when it targets manufacturing360."""
    if is_protected_url(url, manufacturing_url):
        raise ProtectedDatabaseError(
            f"Refusing to use the manufacturing360 database for {purpose}. The application never writes to "
            "manufacturing360: it is read only through src.data.m360 (a verified read-only session). "
            "Point this setting at a different database, or run with DATA_BACKEND=hybrid."
        )
    return str(url)
