"""
capy-learning: Database initialization and schema.
Single responsibility: define + create the SQLite schema.
"""

import sqlite3
import os

DB_PATH = os.path.expanduser("~/.capy-learning/data/memory.db")


def get_db(path: str = DB_PATH) -> sqlite3.Connection:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA cache_size=-32768")  # 32MB
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


SCHEMA = """
-- Core reflections table
CREATE TABLE IF NOT EXISTS reflections (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    ts             TEXT    NOT NULL DEFAULT (datetime('now')),
    task_summary   TEXT,
    app            TEXT,
    runtime        TEXT,           -- native | web | electron | terminal
    actions_used   TEXT,           -- JSON array of cua commands
    outcome        TEXT,           -- success | failure | partial
    what_worked    TEXT,
    what_failed    TEXT,
    lesson         TEXT    NOT NULL,
    conditions     TEXT,
    tags           TEXT,           -- JSON array
    confidence     REAL    DEFAULT 0.7,
    quality_score  REAL    DEFAULT 0.0,
    access_count   INTEGER DEFAULT 0,
    last_accessed  TEXT
);

-- FTS5 full-text index (BM25 ranking built-in)
CREATE VIRTUAL TABLE IF NOT EXISTS reflections_fts USING fts5(
    task_summary, app, runtime, actions_used,
    what_worked, what_failed, lesson, conditions, tags,
    content='reflections',
    content_rowid='id',
    tokenize='unicode61 remove_diacritics 1'
);

-- Keep FTS in sync on insert
CREATE TRIGGER IF NOT EXISTS reflections_ai
AFTER INSERT ON reflections BEGIN
    INSERT INTO reflections_fts(rowid, task_summary, app, runtime, actions_used,
        what_worked, what_failed, lesson, conditions, tags)
    VALUES (new.id, new.task_summary, new.app, new.runtime, new.actions_used,
        new.what_worked, new.what_failed, new.lesson, new.conditions, new.tags);
END;

-- Keep FTS in sync on delete
CREATE TRIGGER IF NOT EXISTS reflections_ad
AFTER DELETE ON reflections BEGIN
    INSERT INTO reflections_fts(reflections_fts, rowid, task_summary, app, runtime,
        actions_used, what_worked, what_failed, lesson, conditions, tags)
    VALUES ('delete', old.id, old.task_summary, old.app, old.runtime, old.actions_used,
        old.what_worked, old.what_failed, old.lesson, old.conditions, old.tags);
END;

-- TF-IDF vectors for semantic similarity (no external model needed)
CREATE TABLE IF NOT EXISTS tfidf_vectors (
    reflection_id  INTEGER PRIMARY KEY,
    vector_json    TEXT    NOT NULL    -- JSON {term: tfidf_score}
);

-- Co-occurrence patterns (pattern strategy in proactive retrieval)
CREATE TABLE IF NOT EXISTS memory_cooccurrence (
    query_hash  TEXT    NOT NULL,
    memory_id   INTEGER NOT NULL,
    frequency   INTEGER DEFAULT 1,
    last_seen   INTEGER,
    PRIMARY KEY (query_hash, memory_id)
);

-- Access log (frequency strategy in proactive retrieval)
CREATE TABLE IF NOT EXISTS access_log (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    memory_id   INTEGER NOT NULL,
    query_text  TEXT,
    query_hash  TEXT,
    accessed_at INTEGER NOT NULL
);

-- Segments: recurring action sequence patterns
CREATE TABLE IF NOT EXISTS segments (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    pattern_key   TEXT    UNIQUE,
    actions       TEXT,           -- JSON array
    task_types    TEXT,           -- JSON array
    success_count INTEGER DEFAULT 0,
    failure_count INTEGER DEFAULT 0,
    total_count   INTEGER DEFAULT 0,
    graduated     INTEGER DEFAULT 0,
    first_seen    TEXT,
    last_seen     TEXT
);

-- Graduated skills (promoted from segments)
CREATE TABLE IF NOT EXISTS skills (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    name            TEXT    UNIQUE,
    description     TEXT,
    trigger_pattern TEXT,
    action_sequence TEXT,           -- JSON
    success_rate    REAL,
    use_count       INTEGER DEFAULT 0,
    fail_count      INTEGER DEFAULT 0,
    created_at      TEXT    DEFAULT (datetime('now'))
);
"""


def init_db(path: str = DB_PATH) -> None:
    """Create all tables and indexes. Safe to call multiple times."""
    conn = get_db(path)
    conn.executescript(SCHEMA)
    conn.commit()
    conn.close()
