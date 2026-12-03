"""SQLite schema and connection helper."""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS batches (
    id TEXT PRIMARY KEY,
    state TEXT NOT NULL,
    label TEXT NOT NULL DEFAULT '',
    settings_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    approved_at TEXT
);
CREATE TABLE IF NOT EXISTS files (
    id TEXT PRIMARY KEY,
    batch_id TEXT NOT NULL REFERENCES batches(id),
    original_name TEXT NOT NULL,
    stored_path TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,
    source_key TEXT,
    row_count INTEGER,
    added_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS transactions (
    id TEXT PRIMARY KEY,
    batch_id TEXT NOT NULL REFERENCES batches(id),
    seq INTEGER NOT NULL,
    data TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_txn_batch ON transactions(batch_id, seq);
CREATE TABLE IF NOT EXISTS import_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_key TEXT NOT NULL,
    external_id TEXT,
    fingerprint TEXT NOT NULL,
    batch_id TEXT NOT NULL,
    txn_id TEXT NOT NULL,
    firefly_group_id TEXT,
    imported_at TEXT NOT NULL,
    active INTEGER NOT NULL DEFAULT 1,
    synced_at TEXT,
    missing_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_hist_fp ON import_history(fingerprint);
CREATE INDEX IF NOT EXISTS idx_hist_ext ON import_history(source_key, external_id);
CREATE TABLE IF NOT EXISTS app_settings (
    name TEXT PRIMARY KEY,
    value_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS upload_groups (
    batch_id TEXT NOT NULL REFERENCES batches(id),
    txn_id TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    status TEXT NOT NULL,
    firefly_group_id TEXT,
    error TEXT,
    attempts INTEGER NOT NULL DEFAULT 0,
    verified INTEGER,
    verify_note TEXT,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (batch_id, txn_id)
);
"""


def connect(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(path), timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_db(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing_conn(path) as conn:
        conn.executescript(SCHEMA)
        # Explicit, additive migration: older DBs predate the sync columns. No data
        # is rewritten; existing rows are treated as active and unsynced.
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(import_history)")}
        for name, ddl in (("active", "INTEGER NOT NULL DEFAULT 1"),
                          ("synced_at", "TEXT"), ("missing_at", "TEXT")):
            if name not in cols:
                conn.execute(f"ALTER TABLE import_history ADD COLUMN {name} {ddl}")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_hist_active ON import_history(active)")


@contextmanager
def closing_conn(path: Path):
    """Open a connection, commit on success / roll back on error, always close."""
    conn = connect(path)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
