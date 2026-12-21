"""SQLite storage. The database is the source of truth (SRS 17); history is append-only (SRS 21)."""
import json
import sqlite3
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY, run_date TEXT, started_at TEXT, finished_at TEXT,
    status TEXT, demo INTEGER DEFAULT 0, summary_json TEXT
);
CREATE TABLE IF NOT EXISTS agent_exec (
    id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT, agent TEXT, status TEXT,
    started_at TEXT, finished_at TEXT, attempts INTEGER, message TEXT
);
CREATE TABLE IF NOT EXISTS platform_status (
    platform TEXT PRIMARY KEY, last_attempt TEXT, last_success TEXT, last_status TEXT,
    last_message TEXT, unsupported_fields TEXT
);
CREATE TABLE IF NOT EXISTS source_records (
    platform TEXT, source_id TEXT, title TEXT, authors_json TEXT, doi TEXT, year INTEGER,
    venue TEXT, doc_type TEXT, category TEXT, url TEXT, citations INTEGER,
    first_seen TEXT, last_seen TEXT, state TEXT, missing_since TEXT, miss_count INTEGER DEFAULT 0,
    meta_hash TEXT, raw_json TEXT,
    PRIMARY KEY (platform, source_id)
);
CREATE TABLE IF NOT EXISTS record_versions (
    id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT, platform TEXT, source_id TEXT,
    observed_at TEXT, meta_hash TEXT, metadata_json TEXT
);
CREATE TABLE IF NOT EXISTS state_transitions (
    id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT, platform TEXT, source_id TEXT,
    at TEXT, from_state TEXT, to_state TEXT
);
CREATE TABLE IF NOT EXISTS citation_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT, run_date TEXT, platform TEXT,
    source_id TEXT, observed_at TEXT, citations INTEGER, prev_citations INTEGER, delta INTEGER
);
CREATE TABLE IF NOT EXISTS metric_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT, run_date TEXT, platform TEXT,
    observed_at TEXT, metric TEXT, value REAL, kind TEXT
);
CREATE TABLE IF NOT EXISTS canonical (
    canonical_id TEXT PRIMARY KEY, run_id TEXT, title TEXT, doi TEXT, year INTEGER, authors TEXT,
    category TEXT, in_scopus TEXT, in_scholar TEXT, in_researgence TEXT, status TEXT,
    confidence REAL, match_category TEXT, evidence TEXT, members_json TEXT,
    first_detected TEXT, last_detected TEXT, next_action TEXT, links TEXT
);
CREATE TABLE IF NOT EXISTS possible_matches (
    id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT, platform_a TEXT, source_a TEXT, title_a TEXT,
    platform_b TEXT, source_b TEXT, title_b TEXT, score REAL, category TEXT, evidence TEXT
);
CREATE TABLE IF NOT EXISTS reconciliation_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT, run_date TEXT, canonical_id TEXT, status TEXT
);
CREATE TABLE IF NOT EXISTS dup_candidates (
    id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT, run_date TEXT, author_id TEXT, name TEXT,
    affiliation TEXT, doc_count INTEGER, confidence TEXT, score REAL, supporting TEXT,
    conflicting TEXT, url TEXT
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT, run_date TEXT, created_at TEXT,
    severity TEXT, type TEXT, platform TEXT, ref TEXT, message TEXT, event_key TEXT,
    evidence TEXT
);
CREATE TABLE IF NOT EXISTS alert_state (
    event_key TEXT PRIMARY KEY, status TEXT, last_sent_at TEXT
);
CREATE TABLE IF NOT EXISTS notifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT, kind TEXT, recipient TEXT, subject TEXT,
    created_at TEXT, attempts INTEGER, status TEXT, error TEXT
);
CREATE TABLE IF NOT EXISTS workbook_exports (
    id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT, path TEXT, created_at TEXT, status TEXT
);
CREATE TABLE IF NOT EXISTS audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT, at TEXT, actor TEXT, action TEXT, detail TEXT
);
"""


def connect(path: str) -> sqlite3.Connection:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.executescript(SCHEMA)
    return con


def audit(con, run_id, at, actor, action, detail=None):
    con.execute(
        "INSERT INTO audit(run_id, at, actor, action, detail) VALUES (?,?,?,?,?)",
        (run_id, at, actor, action, json.dumps(detail) if detail is not None else None),
    )
