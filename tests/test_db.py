import sqlite3

import pytest

from xdigest.db import REPO_ROOT, connect, migrate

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
    "commands",
}


def test_migrate_creates_every_table_once(tmp_path):
    conn = connect(tmp_path / "x.db")
    n = len(list((REPO_ROOT / "migrations").glob("*.sql")))
    assert migrate(conn) == n
    assert migrate(conn) == 0
    names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert TABLES <= names


def test_file_db_uses_wal_and_foreign_keys(tmp_path):
    conn = connect(tmp_path / "x.db")
    migrate(conn)
    assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO story_posts VALUES (999, 'missing')")


def test_posts_rebuild_keeps_rows_and_allows_untracked_authors(tmp_path):
    import shutil

    mig = tmp_path / "migrations"
    mig.mkdir()
    shutil.copy(REPO_ROOT / "migrations" / "0001_init.sql", mig)
    conn = connect(tmp_path / "x.db")
    migrate(conn, mig)
    conn.execute(
        "INSERT INTO accounts (user_id, handle, tier, source, added_at, "
        "tier_changed_at) VALUES ('1', 'ada', 'core', 'seed', 't', 't')"
    )
    conn.execute(
        "INSERT INTO posts (post_id, author_id, created_at, text, lane, fetched_at) "
        "VALUES ('9', '1', 't', 'x', 'api', 't')"
    )
    conn.execute(
        "INSERT INTO scores (post_id, relevance, category, story_key, scored_at, "
        "model) VALUES ('9', 5, 'research', 'k', 't', 'm')"
    )
    conn.commit()
    for f in sorted((REPO_ROOT / "migrations").glob("*.sql")):
        shutil.copy(f, mig)
    migrate(conn)
    assert conn.execute("SELECT author_handle FROM posts").fetchone()[0] == "ada"
    assert conn.execute("SELECT COUNT(*) FROM scores").fetchone()[0] == 1
    conn.execute(
        "INSERT INTO posts (post_id, author_id, author_handle, created_at, text, lane, "
        "fetched_at) VALUES ('10', '999', 'outsider', 't', 'x', 'grok', 't')"
    )
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
