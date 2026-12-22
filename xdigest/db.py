"""SQLite connection and the migrations runner. One file: data/xdigest.db."""

from __future__ import annotations

import os
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
MIGRATIONS_DIR = REPO_ROOT / "migrations"
DEFAULT_DB = "data/xdigest.db"


def db_path() -> Path:
    return Path(os.environ.get("XDIGEST_DB") or DEFAULT_DB)


def connect(path: str | Path) -> sqlite3.Connection:
    """Open the database with foreign keys on and, for files, WAL mode."""
    path = str(path)
    if path != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    if path != ":memory:":
        conn.execute("PRAGMA journal_mode = WAL")
    return conn


def migrate(conn: sqlite3.Connection, migrations_dir: Path = MIGRATIONS_DIR) -> int:
    """Apply every migration not yet applied, in filename order. Returns how many ran."""
    conn.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations "
        "(version TEXT PRIMARY KEY, applied_at TEXT NOT NULL)"
    )
    done = {r[0] for r in conn.execute("SELECT version FROM schema_migrations")}
    applied = 0
    for file in sorted(migrations_dir.glob("*.sql")):
        if file.stem in done:
            continue
        stamp = utcnow_iso()
        # SQLite's table-rebuild procedure: foreign keys off around the transaction, then a
        # check before commit, so a migration can recreate a table that others reference.
        conn.execute("PRAGMA foreign_keys = OFF")
        try:
            conn.executescript(
                f"BEGIN;\n{file.read_text()}\n"
                f"INSERT INTO schema_migrations VALUES ('{file.stem}', '{stamp}');"
            )
            broken = conn.execute("PRAGMA foreign_key_check").fetchall()
            if broken:
                conn.rollback()
                raise sqlite3.IntegrityError(f"{file.name} breaks foreign keys: {broken[:3]}")
            conn.commit()
        finally:
            conn.execute("PRAGMA foreign_keys = ON")
        applied += 1
    return applied


def utcnow_iso() -> str:
    return iso(datetime.now(UTC))


def iso(dt: datetime) -> str:
    """ISO 8601 UTC text, the only timestamp format stored."""
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def kv_get(conn: sqlite3.Connection, key: str) -> str | None:
    row = conn.execute("SELECT value FROM kv WHERE key = ?", (key,)).fetchone()
    return row[0] if row else None


def kv_set(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO kv (key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, value),
    )
