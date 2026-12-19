import sqlite3

import pytest

from xdigest.db import connect, migrate

TABLES = {
    "accounts",
    "posts",
    "scores",
    "stories",
    "story_posts",
    "digests",
    "digest_items",
    "feedback",
    "account_refs",
    "candidates",
    "review_proposals",
    "misses",
    "spend_ledger",
    "runs",
    "kv",
}


def test_migrate_creates_every_table_once(tmp_path):
    conn = connect(tmp_path / "x.db")
    assert migrate(conn) == 1
    assert migrate(conn) == 0
    names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert TABLES <= names


def test_file_db_uses_wal_and_foreign_keys(tmp_path):
    conn = connect(tmp_path / "x.db")
    migrate(conn)
    assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO story_posts VALUES (999, 'missing')")
