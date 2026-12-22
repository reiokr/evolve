#!/usr/bin/env python3
"""evolve — collaboration continuity & evolution layer for OpenCode 2.

Local-first, dependency-free (Python stdlib) companion to `memo` (memory /
preferences) and `rewind` (file checkpoints). Evolve restores the working
state of previous sessions (workstreams, snapshots, decisions, git/rewind
trust), syncs confirmed rules to Memo through an idempotent outbox, and keeps
operational telemetry separate from long-lived collaboration evidence.

Storage lives in ~/.local/share/evolve/evolve.db (override with EVOLVE_HOME).
Run `evolve --help` or `evolve <command> --help` for usage.
"""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import re
import shutil
import sqlite3
import stat
import statistics
import subprocess
import sys
import time
import unicodedata
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator

VERSION = "0.1.0"

PRIMARY_IDENTITY = "reio-primary"
DEFAULT_CONTEXT_BUDGET = 1500
MIN_CONTEXT_BUDGET = 300
MAX_CONTEXT_BUDGET = 4000
DEFAULT_COMPACTION_BUDGET = 800
DEFAULT_SYNC_BACKOFF = [5, 30, 300]

DEFAULT_IDENTITY_PROPERTIES = {
    "continuity": True,
    "adaptive_behavior": True,
    "cross_project_memory": True,
    "cross_model_identity": True,
}

STOPWORDS = {
    # Generic grammar / conversational words (never enough on their own to identify a workstream).
    "ja", "on", "ei", "et", "see", "kui", "ka", "ma", "sa", "ta", "me", "te", "nad",
    "the", "a", "an", "to", "of", "and", "or", "in", "for", "with", "without", "from",
    "into", "on", "at", "by", "as", "is", "are", "was", "were", "be", "been", "it",
    "its", "this", "that", "these", "those", "we", "our", "my", "your", "their",
    "let", "lets", "please", "palun", "voiks", "voime", "jätkame", "jätka",
    "continue", "develop", "development",
    # Generic verbs / nouns common to almost every task description.
    "add", "adds", "added", "new", "use", "using", "make", "makes", "fix", "fixes",
    "update", "updates", "implement", "implements", "create", "creates", "run",
    "runs", "test", "tests", "testing", "file", "files", "code", "app", "apps",
    "application", "data", "model", "models", "feature", "features",
    "task", "tasks", "work", "project", "projects", "repo", "repository", "simple",
    "small", "also", "only", "just", "more", "most", "some", "any", "all", "each",
    "per", "via", "based", "todo", "todos", "when", "then", "will", "should", "need",
    "needs", "want", "can", "do", "does", "done", "have", "has", "had", "but",
}

KEY_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,47}$")
_ERROR_CODE_RE = re.compile(r"\b(?:[A-Z][A-Z0-9_]{2,}|errno[- ]?\d+|E\d{2,3})\b")

# Same secret patterns as memo.py (local copy; no cross-project imports).
_SECRET_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("private key", re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")),
    ("OpenAI-style key", re.compile(r"\bsk-[A-Za-z0-9][A-Za-z0-9_-]{12,}")),
    ("GitHub token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})")),
    ("AWS access key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("Slack token", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}")),
    ("generic secret", re.compile(
        r"(?i)\b(?:api[_-]?key|apikey|secret|password|passwd|access[_-]?token|auth[_-]?token|bearer)"
        r"\s*[:=]\s*['\"]?[A-Za-z0-9_\-./+]{16,}"
    )),
    ("JWT", re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}")),
    ("Bearer token", re.compile(r"(?i)\bBearer\s+[A-Za-z0-9_\-./+]{16,}")),
]


class EvolveError(Exception):
    """User-facing error."""


# --------------------------------------------------------------------------- paths / helpers


def store_dir() -> Path:
    return Path(os.environ.get("EVOLVE_HOME") or (Path.home() / ".local/share/evolve")).expanduser()


def db_path() -> Path:
    return store_dir() / "evolve.db"


def memo_bin() -> str:
    return (os.environ.get("MEMO_BIN") or shutil.which("memo")
            or str(Path.home() / ".local" / "bin" / "memo"))


def rewind_bin() -> str:
    return (os.environ.get("REWIND_BIN") or shutil.which("rewind")
            or str(Path.home() / ".local" / "bin" / "rewind"))


def now_ts() -> float:
    return time.time()


def json_dump(obj: Any) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2))


def _collapse(text: Any) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def _truncate(text: str, limit: int) -> str:
    text = str(text or "")
    if limit <= 0:
        return ""
    if len(text) <= limit:
        return text
    if limit == 1:
        return "…"
    return text[: limit - 1].rstrip() + "…"


def _norm_ws(text: Any) -> str:
    return _collapse(text)


def fmt_time(ts: Any) -> str:
    try:
        return datetime.fromtimestamp(float(ts)).strftime("%Y-%m-%d %H:%M")
    except Exception:
        return "unknown"


def fmt_ago(ts: Any, now: float | None = None) -> str:
    try:
        delta = max(0.0, (now if now is not None else now_ts()) - float(ts))
    except Exception:
        return "unknown"
    if delta < 60:
        return "just now"
    if delta < 3600:
        return f"{int(delta // 60)}m ago"
    if delta < 86400:
        return f"{int(delta // 3600)}h ago"
    return f"{int(delta // 86400)}d ago"


def _short_hash(value: Any, n: int = 7) -> str:
    s = str(value or "")
    return s[:n] if s else "none"


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _canonical_json(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _loads_json(text: Any, default: Any) -> Any:
    if text is None or text == "":
        return default
    if not isinstance(text, str):
        return text
    try:
        val = json.loads(text)
    except Exception:
        return default
    if isinstance(default, list) and not isinstance(val, list):
        return default
    if isinstance(default, dict) and not isinstance(val, dict):
        return default
    return val


def slugify(name: str) -> str:
    norm = unicodedata.normalize("NFKD", str(name or ""))
    norm = "".join(ch for ch in norm if not unicodedata.combining(ch))
    norm = norm.lower()
    norm = re.sub(r"[^a-z0-9]+", "-", norm).strip("-")
    if not norm:
        norm = "workstream"
    norm = norm[:48].strip("-")
    return norm or "workstream"


def validate_workstream_key(key: str) -> str:
    k = str(key or "").strip().lower()
    if not KEY_RE.match(k):
        raise EvolveError(f"invalid workstream key {key!r}: use 1-48 chars [a-z0-9-], starting with a letter/digit")
    return k


def tokenize(text: Any) -> set[str]:
    norm = unicodedata.normalize("NFKD", str(text or ""))
    norm = "".join(ch for ch in norm if not unicodedata.combining(ch)).lower()
    return {t for t in re.findall(r"[a-z0-9]+", norm) if t and t not in STOPWORDS}


# --------------------------------------------------------------------------- sanitising / secrets


def redact_text(text: Any) -> str:
    s = str(text if text is not None else "")
    for _label, rx in _SECRET_PATTERNS:
        s = rx.sub("[redacted]", s)
    return s


def sanitize_text(text: Any, max_chars: int | None = None, collapse: bool = False) -> str:
    s = redact_text(text)
    if collapse:
        s = _collapse(s)
    if max_chars is not None and len(s) > max_chars:
        s = _truncate(s, max_chars)
    return s


def _clean_payload_value(value: Any, depth: int = 0) -> Any:
    if depth > 6:
        return "[truncated]"
    if isinstance(value, str):
        return sanitize_text(value, 2000)
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    if isinstance(value, list):
        return [_clean_payload_value(v, depth + 1) for v in value[:50]]
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for i, (k, v) in enumerate(value.items()):
            if i >= 100:
                break
            out[str(k)[:100]] = _clean_payload_value(v, depth + 1)
        return out
    return sanitize_text(str(value), 500)


def safe_payload_json(obj: Any, max_total: int = 32000) -> str:
    cleaned = _clean_payload_value(obj if obj is not None else {})
    text = json.dumps(cleaned, ensure_ascii=False, separators=(",", ":"))
    if len(text) > max_total:
        text = json.dumps({"truncated": True, "chars": len(text)}, ensure_ascii=False, separators=(",", ":"))
    return text


# --------------------------------------------------------------------------- store / schema


SCHEMA = """
CREATE TABLE IF NOT EXISTS identities (
    identity_id     TEXT PRIMARY KEY,
    name            TEXT NOT NULL,
    owner           TEXT NOT NULL,
    version         INTEGER NOT NULL DEFAULT 1,
    properties_json TEXT NOT NULL,
    created_ts      REAL NOT NULL,
    updated_ts      REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS identity_versions (
    identity_id  TEXT NOT NULL,
    version      INTEGER NOT NULL,
    ts           REAL NOT NULL,
    reason       TEXT NOT NULL,
    profile_json TEXT NOT NULL,
    PRIMARY KEY (identity_id, version)
);

CREATE TABLE IF NOT EXISTS projects (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    root          TEXT NOT NULL UNIQUE,
    name          TEXT NOT NULL,
    first_seen_ts REAL NOT NULL,
    last_seen_ts  REAL NOT NULL,
    metadata_json TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS workstreams (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id       INTEGER NOT NULL REFERENCES projects(id),
    key              TEXT NOT NULL,
    name             TEXT NOT NULL,
    objective        TEXT NOT NULL DEFAULT '',
    status           TEXT NOT NULL DEFAULT 'active'
                       CHECK (status IN ('active','paused','completed','archived')),
    next_action      TEXT,
    last_session_id  TEXT,
    last_snapshot_id INTEGER,
    created_ts       REAL NOT NULL,
    updated_ts       REAL NOT NULL,
    completed_ts     REAL,
    UNIQUE (project_id, key)
);
CREATE INDEX IF NOT EXISTS idx_workstreams_project_status
    ON workstreams(project_id, status, updated_ts DESC);

CREATE TABLE IF NOT EXISTS sessions (
    id                   TEXT PRIMARY KEY,
    project_id           INTEGER NOT NULL REFERENCES projects(id),
    workstream_id        INTEGER REFERENCES workstreams(id),
    identity_id          TEXT NOT NULL REFERENCES identities(identity_id),
    status               TEXT NOT NULL DEFAULT 'active'
                           CHECK (status IN ('active','idle','archived')),
    title                TEXT,
    model_json           TEXT,
    task_class           TEXT,
    task_signals_json    TEXT NOT NULL DEFAULT '{}',
    objective            TEXT,
    next_action          TEXT,
    manual_json          TEXT,
    context_injections   INTEGER NOT NULL DEFAULT 0,
    context_chars_total  INTEGER NOT NULL DEFAULT 0,
    created_ts           REAL NOT NULL,
    updated_ts           REAL NOT NULL,
    ended_ts             REAL
);
CREATE INDEX IF NOT EXISTS idx_sessions_workstream ON sessions(workstream_id, updated_ts DESC);

CREATE TABLE IF NOT EXISTS session_snapshots (
    id                       INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id               TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    project_id               INTEGER NOT NULL REFERENCES projects(id),
    workstream_id            INTEGER REFERENCES workstreams(id),
    has_plan                 INTEGER NOT NULL DEFAULT 0,
    ts                       REAL NOT NULL,
    trigger                  TEXT NOT NULL,
    source                   TEXT NOT NULL CHECK (source IN ('auto','agent','user')),
    objective                TEXT,
    state_json               TEXT NOT NULL DEFAULT '{}',
    next_action              TEXT,
    decisions_json           TEXT NOT NULL DEFAULT '[]',
    git_branch               TEXT,
    git_commit               TEXT,
    working_tree_clean       INTEGER,
    dirty_files_json         TEXT NOT NULL DEFAULT '[]',
    dirty_fingerprint        TEXT,
    dirty_fingerprint_status TEXT NOT NULL DEFAULT 'unavailable'
                               CHECK (dirty_fingerprint_status IN ('ok','truncated','unavailable')),
    rewind_last_checkpoint   INTEGER,
    rewind_paths_json        TEXT NOT NULL DEFAULT '[]',
    rewind_path_count        INTEGER NOT NULL DEFAULT 0,
    tool_counts_json         TEXT NOT NULL DEFAULT '{}',
    tool_errors              INTEGER NOT NULL DEFAULT 0,
    content_hash             TEXT NOT NULL,
    note                     TEXT,
    created_ts               REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_snap_session_ts ON session_snapshots(session_id, ts DESC);
CREATE INDEX IF NOT EXISTS idx_snap_workstream_ts ON session_snapshots(workstream_id, ts DESC);
CREATE INDEX IF NOT EXISTS idx_snap_project_ts ON session_snapshots(project_id, ts DESC);

CREATE TABLE IF NOT EXISTS decisions (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id         INTEGER NOT NULL REFERENCES projects(id),
    workstream_id      INTEGER REFERENCES workstreams(id),
    session_id         TEXT,
    decision           TEXT NOT NULL,
    reasoning_json     TEXT NOT NULL DEFAULT '[]',
    alternatives_json  TEXT NOT NULL DEFAULT '[]',
    status             TEXT NOT NULL DEFAULT 'active'
                         CHECK (status IN ('active','superseded','rejected','proposed')),
    supersedes         INTEGER REFERENCES decisions(id),
    source             TEXT NOT NULL DEFAULT 'agent' CHECK (source IN ('agent','user','import')),
    evidence_event_id  INTEGER,
    created_ts         REAL NOT NULL,
    updated_ts         REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_decisions_project_status
    ON decisions(project_id, status, updated_ts DESC);

CREATE TABLE IF NOT EXISTS feedback (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    ts                  REAL NOT NULL,
    session_id          TEXT,
    project_id          INTEGER,
    workstream_id       INTEGER,
    task_id             TEXT,
    user_message_id     TEXT,
    target_event_id     INTEGER,
    source              TEXT NOT NULL CHECK (source IN ('auto','agent','user')),
    category            TEXT NOT NULL,
    signal              TEXT NOT NULL CHECK (signal IN ('positive','negative','neutral')),
    reason              TEXT NOT NULL,
    summary             TEXT,
    excerpt             TEXT,
    requires_validation INTEGER NOT NULL DEFAULT 1,
    created_ts          REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_feedback_session_ts ON feedback(session_id, ts);
CREATE INDEX IF NOT EXISTS idx_feedback_project_ts ON feedback(project_id, ts);

CREATE TABLE IF NOT EXISTS lessons (
    id                      INTEGER PRIMARY KEY AUTOINCREMENT,
    key                     TEXT NOT NULL,
    scope                   TEXT NOT NULL CHECK (scope IN ('global','project')),
    project_id              INTEGER,
    statement               TEXT NOT NULL,
    status                  TEXT NOT NULL DEFAULT 'candidate'
                            CHECK (status IN ('candidate','confirmed','rejected','superseded','disputed')),
    supporting_evidence     INTEGER NOT NULL DEFAULT 0,
    contradicting_evidence  INTEGER NOT NULL DEFAULT 0,
    distinct_tasks          INTEGER NOT NULL DEFAULT 0,
    distinct_sessions       INTEGER NOT NULL DEFAULT 0,
    distinct_projects       INTEGER NOT NULL DEFAULT 0,
    user_confirmations      INTEGER NOT NULL DEFAULT 0,
    first_seen_ts           REAL NOT NULL,
    last_seen_ts            REAL NOT NULL,
    last_validated_ts       REAL,
    confirmed_ts            REAL,
    rejected_ts             REAL,
    reject_reason           TEXT,
    memo_key                TEXT,
    memo_id                 INTEGER,
    memo_sync_state         TEXT NOT NULL DEFAULT 'none'
                            CHECK (memo_sync_state IN ('none','pending','applied','failed','reconciled')),
    created_ts              REAL NOT NULL,
    updated_ts              REAL NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_lessons_active_global
    ON lessons(key) WHERE scope='global' AND status IN ('candidate','confirmed','disputed');
CREATE UNIQUE INDEX IF NOT EXISTS idx_lessons_active_project
    ON lessons(project_id, key) WHERE scope='project' AND status IN ('candidate','confirmed','disputed');
CREATE INDEX IF NOT EXISTS idx_lessons_key_scope ON lessons(key, scope, project_id);

CREATE TABLE IF NOT EXISTS lesson_evidence (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    lesson_id       INTEGER NOT NULL REFERENCES lessons(id) ON DELETE CASCADE,
    kind            TEXT NOT NULL CHECK (kind IN ('feedback','event','user_confirmation')),
    feedback_id     INTEGER REFERENCES feedback(id) ON DELETE CASCADE,
    event_id        INTEGER,
    effect          TEXT NOT NULL CHECK (effect IN ('supports','contradicts','neutral')),
    task_id         TEXT,
    session_id      TEXT,
    project_id      INTEGER,
    note            TEXT,
    added_ts        REAL NOT NULL,
    CHECK ((kind='feedback' AND feedback_id IS NOT NULL)
        OR (kind='event' AND event_id IS NOT NULL)
        OR (kind='user_confirmation'))
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_le_feedback
    ON lesson_evidence(lesson_id, feedback_id, effect) WHERE feedback_id IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS idx_le_event
    ON lesson_evidence(lesson_id, event_id, effect) WHERE event_id IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS idx_le_confirmation
    ON lesson_evidence(lesson_id) WHERE kind='user_confirmation';
CREATE INDEX IF NOT EXISTS idx_le_lesson_effect ON lesson_evidence(lesson_id, effect);

CREATE TABLE IF NOT EXISTS strategies (
    id                      INTEGER PRIMARY KEY AUTOINCREMENT,
    key                     TEXT NOT NULL,
    version                 INTEGER NOT NULL,
    task_class              TEXT NOT NULL,
    hint_text               TEXT NOT NULL,
    applicable_when_json    TEXT NOT NULL DEFAULT '[]',
    avoid_when_json         TEXT NOT NULL DEFAULT '[]',
    status                  TEXT NOT NULL DEFAULT 'candidate'
                            CHECK (status IN ('candidate','experiment','active','retired')),
    verified_outcomes       INTEGER NOT NULL DEFAULT 0,
    config_json             TEXT NOT NULL DEFAULT '{}',
    created_ts              REAL NOT NULL,
    updated_ts              REAL NOT NULL,
    UNIQUE(key, version)
);
CREATE INDEX IF NOT EXISTS idx_strategies_key_status ON strategies(key, status);

CREATE TABLE IF NOT EXISTS evaluations (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id      TEXT NOT NULL,
    project_id      INTEGER,
    workstream_id   INTEGER,
    strategy_id     INTEGER REFERENCES strategies(id),
    arm             TEXT NOT NULL CHECK (arm IN ('control','candidate','none')),
    task_class      TEXT,
    signals_json    TEXT NOT NULL DEFAULT '{}',
    metrics_json    TEXT NOT NULL DEFAULT '{}',
    outcome         TEXT CHECK (outcome IN ('success','failure','unknown')),
    note            TEXT,
    created_ts      REAL NOT NULL,
    updated_ts      REAL NOT NULL,
    UNIQUE(session_id, strategy_id)
);
CREATE INDEX IF NOT EXISTS idx_evaluations_strategy ON evaluations(strategy_id, arm);
CREATE INDEX IF NOT EXISTS idx_evaluations_project ON evaluations(project_id, created_ts);

CREATE TABLE IF NOT EXISTS experiences (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    kind              TEXT NOT NULL,
    statement         TEXT NOT NULL,
    scope             TEXT NOT NULL DEFAULT 'global',
    environment_json  TEXT NOT NULL DEFAULT '{}',
    verification_json TEXT NOT NULL DEFAULT '{}',
    source            TEXT NOT NULL,
    trust             TEXT NOT NULL CHECK (trust IN ('local_verified','untrusted')),
    created_ts        REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_experiences_trust_ts ON experiences(trust, created_ts DESC);

CREATE TABLE IF NOT EXISTS events (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    ts              REAL NOT NULL,
    session_id      TEXT,
    project_id      INTEGER,
    identity_id     TEXT,
    type            TEXT NOT NULL,
    payload_json    TEXT NOT NULL DEFAULT '{}',
    source_event_id TEXT UNIQUE,
    created_ts      REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_events_session_ts ON events(session_id, ts);
CREATE INDEX IF NOT EXISTS idx_events_project_type_ts ON events(project_id, type, ts);

CREATE TABLE IF NOT EXISTS telemetry (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    ts              REAL NOT NULL,
    session_id      TEXT,
    project_id      INTEGER,
    type            TEXT NOT NULL,
    payload_json    TEXT NOT NULL DEFAULT '{}',
    source_event_id TEXT UNIQUE
);
CREATE INDEX IF NOT EXISTS idx_telemetry_session_ts ON telemetry(session_id, ts);
CREATE INDEX IF NOT EXISTS idx_telemetry_type_ts ON telemetry(type, ts);

CREATE TABLE IF NOT EXISTS sync_operations (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    op_key             TEXT NOT NULL UNIQUE,
    target             TEXT NOT NULL CHECK (target IN ('memo')),
    action             TEXT NOT NULL CHECK (action IN ('pref_set','pref_remove')),
    payload_json       TEXT NOT NULL,
    desired_state_json TEXT NOT NULL,
    status             TEXT NOT NULL DEFAULT 'pending'
                         CHECK (status IN ('pending','applied','failed','reconciled')),
    attempts           INTEGER NOT NULL DEFAULT 0,
    last_error         TEXT,
    next_retry_ts      REAL,
    created_ts         REAL NOT NULL,
    updated_ts         REAL NOT NULL,
    applied_ts         REAL
);

CREATE TABLE IF NOT EXISTS project_understanding (
    project_id           INTEGER PRIMARY KEY REFERENCES projects(id),
    vision               TEXT NOT NULL DEFAULT '',
    principles_json      TEXT NOT NULL DEFAULT '[]',
    priorities_json      TEXT NOT NULL DEFAULT '[]',
    current_focus        TEXT,
    open_questions_json  TEXT NOT NULL DEFAULT '[]',
    version              INTEGER NOT NULL DEFAULT 1,
    updated_ts           REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS project_understanding_versions (
    project_id   INTEGER NOT NULL,
    version      INTEGER NOT NULL,
    ts           REAL NOT NULL,
    reason       TEXT NOT NULL,
    snapshot_json TEXT NOT NULL,
    PRIMARY KEY (project_id, version)
);

CREATE TABLE IF NOT EXISTS settings (
    scope      TEXT NOT NULL CHECK (scope IN ('global','project')),
    scope_id   TEXT NOT NULL DEFAULT '',
    key        TEXT NOT NULL,
    value_json TEXT NOT NULL,
    updated_ts REAL NOT NULL,
    PRIMARY KEY (scope, scope_id, key)
);
"""

_SCHEMA_OBJECTS = (
    "identities", "identity_versions", "projects", "workstreams", "sessions",
    "session_snapshots", "decisions", "feedback", "lessons", "lesson_evidence",
    "strategies", "evaluations", "experiences", "events", "telemetry", "sync_operations",
    "project_understanding", "project_understanding_versions", "settings",
)


_SNAPSHOT_COLUMN_DDL = {
    "has_plan": "INTEGER NOT NULL DEFAULT 0",
}


def _missing_snapshot_columns(conn: sqlite3.Connection) -> dict[str, str]:
    try:
        cols = {str(r[1]) for r in conn.execute("PRAGMA table_info(session_snapshots)").fetchall()}
    except sqlite3.Error:
        return dict(_SNAPSHOT_COLUMN_DDL)
    return {name: ddl for name, ddl in _SNAPSHOT_COLUMN_DDL.items() if name not in cols}


def _schema_ready(conn: sqlite3.Connection) -> bool:
    try:
        row = conn.execute("SELECT COUNT(*) AS n FROM sqlite_master WHERE type='table' AND name IN (%s)"
                           % ",".join("?" for _ in _SCHEMA_OBJECTS), _SCHEMA_OBJECTS).fetchone()
        if int(row["n"]) != len(_SCHEMA_OBJECTS):
            return False
        if int(conn.execute("PRAGMA user_version").fetchone()[0]) < 5:
            return False
        return not _missing_snapshot_columns(conn)
    except sqlite3.Error:
        return False


def _initialize_db(conn: sqlite3.Connection) -> None:
    """Create schema + WAL once, serialized across processes with flock."""
    if _schema_ready(conn):
        return
    lock_path = store_dir() / ".init.lock"
    lock_file = None
    try:
        lock_file = open(lock_path, "w")
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
    except OSError:
        lock_file = None
    try:
        if _schema_ready(conn):
            return
        last_exc: Exception | None = None
        for attempt in range(40):
            try:
                conn.execute("PRAGMA journal_mode=WAL").fetchone()
                conn.executescript(SCHEMA)
                ts = now_ts()
                for col, ddl in _missing_snapshot_columns(conn).items():
                    try:
                        conn.execute(f"ALTER TABLE session_snapshots ADD COLUMN {col} {ddl}")
                    except sqlite3.OperationalError as exc:
                        if "duplicate column" not in str(exc).lower():
                            raise
                # v2 backfill: snapshots that carry actual state (manual fields or todos) are "planful".
                conn.execute(
                    "UPDATE session_snapshots SET has_plan=1"
                    " WHERE has_plan=0 AND state_json IS NOT NULL AND state_json NOT IN ('', '{}')"
                )
                conn.execute(
                    "INSERT OR IGNORE INTO identities(identity_id,name,owner,version,properties_json,created_ts,updated_ts)"
                    " VALUES(?,?,?,?,?,?,?)",
                    (PRIMARY_IDENTITY, "Evolve", "reio", 1,
                     json.dumps(DEFAULT_IDENTITY_PROPERTIES, ensure_ascii=False), ts, ts),
                )
                default_profile = {
                    "identity": {
                        "name": "Evolve", "owner": "reio",
                        "properties": dict(DEFAULT_IDENTITY_PROPERTIES),
                    },
                    "rules": [],
                }
                conn.execute(
                    "INSERT OR IGNORE INTO identity_versions(identity_id,version,ts,reason,profile_json)"
                    " VALUES(?,?,?,?,?)",
                    (PRIMARY_IDENTITY, 1, ts, "initial",
                     json.dumps(default_profile, ensure_ascii=False, separators=(",", ":"))),
                )
                # v3: enrich pre-v3 initial profile with identity metadata (no user rules existed yet).
                ident_row = conn.execute(
                    "SELECT name, owner, properties_json FROM identities WHERE identity_id=?",
                    (PRIMARY_IDENTITY,),
                ).fetchone()
                if ident_row is not None:
                    legacy_profile = json.dumps({"rules": []}, ensure_ascii=False)
                    enriched_profile = {
                        "identity": {
                            "name": ident_row["name"], "owner": ident_row["owner"],
                            "properties": _loads_json(ident_row["properties_json"],
                                                      dict(DEFAULT_IDENTITY_PROPERTIES)),
                        },
                        "rules": [],
                    }
                    conn.execute(
                        "UPDATE identity_versions SET profile_json=?"
                        " WHERE identity_id=? AND version=1 AND profile_json IN (?, ?, ?)",
                        (json.dumps(enriched_profile, ensure_ascii=False, separators=(",", ":")),
                         PRIMARY_IDENTITY, legacy_profile,
                         json.dumps({"rules": []}), json.dumps({"rules": []}, ensure_ascii=False, separators=(",", ":"))),
                    )
                conn.execute("PRAGMA user_version=5")
                return
            except sqlite3.OperationalError as exc:
                msg = str(exc).lower()
                if "locked" not in msg and "busy" not in msg:
                    raise
                last_exc = exc
                time.sleep(0.05 * min(attempt + 1, 8))
        if last_exc is not None:
            raise last_exc
    finally:
        if lock_file is not None:
            try:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass
            lock_file.close()


def connect() -> sqlite3.Connection:
    root = store_dir()
    root.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(root, 0o700)
    except OSError:
        pass
    conn = sqlite3.connect(str(db_path()), timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.isolation_level = None
    conn.execute("PRAGMA busy_timeout=15000")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA foreign_keys=ON")
    if not _schema_ready(conn):
        _initialize_db(conn)
    for suffix in ("", "-wal", "-shm"):
        try:
            os.chmod(str(db_path()) + suffix, 0o600)
        except OSError:
            pass
    return conn


@contextmanager
def write_txn(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
        conn.execute("COMMIT")
    except BaseException:
        try:
            conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        raise


# --------------------------------------------------------------------------- settings


def get_setting(conn: sqlite3.Connection, key: str, scope: str = "global",
                scope_id: str = "", default: Any = None) -> Any:
    row = conn.execute(
        "SELECT value_json FROM settings WHERE scope=? AND scope_id=? AND key=?",
        (scope, scope_id or "", key),
    ).fetchone()
    if row is None:
        return default
    return _loads_json(row["value_json"], default if default is not None else {})


def set_setting(conn: sqlite3.Connection, key: str, value: Any, scope: str = "global",
                scope_id: str = "", ts: float | None = None) -> None:
    conn.execute(
        "INSERT INTO settings(scope,scope_id,key,value_json,updated_ts) VALUES(?,?,?,?,?)"
        " ON CONFLICT(scope,scope_id,key) DO UPDATE SET value_json=excluded.value_json, updated_ts=excluded.updated_ts",
        (scope, scope_id or "", key, json.dumps(value, ensure_ascii=False), ts if ts is not None else now_ts()),
    )


# --------------------------------------------------------------------------- subprocess / git / rewind


def _run(cmd: list[str], cwd: str | None, timeout: float, *, text: bool = True,
         env: dict[str, str] | None = None) -> tuple[int, Any, Any]:
    empty: Any = "" if text else b""
    try:
        proc = subprocess.run(
            cmd,
            cwd=cwd if (cwd and os.path.isdir(cwd)) else None,
            capture_output=True,
            timeout=timeout,
            text=text,
            env=env,
        )
        return proc.returncode, proc.stdout, proc.stderr
    except subprocess.TimeoutExpired:
        return 124, empty, "timeout"
    except (OSError, ValueError) as exc:
        return 127, empty, str(exc)


def resolve_project_root(cwd: str | None = None) -> str:
    """Git top-level of cwd, falling back to the normalized cwd path."""
    cwd_abs = os.path.realpath(os.path.abspath(cwd or os.getcwd()))
    try:
        proc = subprocess.run(
            ["git", "-C", cwd_abs, "rev-parse", "--show-toplevel"],
            capture_output=True, timeout=1.5, text=True,
            env={**os.environ, "GIT_OPTIONAL_LOCKS": "0", "LC_ALL": "C"},
        )
        if proc.returncode == 0 and proc.stdout.strip():
            return os.path.realpath(proc.stdout.strip())
    except Exception:
        pass
    return cwd_abs


def _git_env() -> dict[str, str]:
    return {**os.environ, "GIT_OPTIONAL_LOCKS": "0", "LC_ALL": "C"}


def _git_read_file_digest(path: str) -> bytes:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.digest()


def git_info(cwd: str | None = None, *, compute_fingerprint: bool = True) -> dict[str, Any]:
    """Read-only git state + content-sensitive dirty_fingerprint (AD-13)."""
    repo = resolve_project_root(cwd)
    result: dict[str, Any] = {
        "is_git": False,
        "repo": None,
        "branch": None,
        "head": None,
        "working_tree_clean": None,
        "dirty_files": [],
        "dirty_fingerprint": None,
        "dirty_fingerprint_status": "unavailable",
        "unborn": False,
    }
    env = _git_env()
    rc, out, _err = _run(["git", "-C", repo, "rev-parse", "--is-inside-work-tree"], repo, 1.0, env=env)
    if rc != 0 or str(out).strip() != "true":
        return result
    result["is_git"] = True
    result["repo"] = repo
    rc, out, _ = _run(["git", "-C", repo, "rev-parse", "--abbrev-ref", "HEAD"], repo, 1.0, env=env)
    if rc == 0 and str(out).strip():
        result["branch"] = str(out).strip()
    rc, out, _ = _run(["git", "-C", repo, "rev-parse", "--verify", "HEAD"], repo, 1.0, env=env)
    if rc == 0 and str(out).strip():
        result["head"] = str(out).strip()
    else:
        result["unborn"] = True

    rc, out, _err = _run(
        ["git", "-C", repo, "status", "--porcelain=v1", "-z", "--untracked-files=all"],
        repo, 1.5, text=False, env=env,
    )
    if rc != 0 or not isinstance(out, bytes):
        result["working_tree_clean"] = None
        result["dirty_fingerprint_status"] = "unavailable"
        return result

    entries: list[tuple[str, str]] = []
    tokens = out.split(b"\0")
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if not tok:
            i += 1
            continue
        if len(tok) >= 4 and tok[2:3] == b" ":
            xy = tok[:2].decode("utf-8", "replace")
            path = tok[3:].decode("utf-8", "replace")
            entries.append((xy, path))
            if ("R" in xy or "C" in xy) and i + 1 < len(tokens):
                i += 1  # skip original path of rename/copy
        i += 1

    result["working_tree_clean"] = len(entries) == 0
    result["dirty_files"] = [p for _xy, p in entries][:50]
    if not entries:
        result["dirty_fingerprint_status"] = "ok"
        return result
    if not compute_fingerprint:
        return result

    deadline = time.monotonic() + 2.0
    truncated = False

    def remaining() -> float:
        rem = deadline - time.monotonic()
        if rem <= 0.05:
            raise TimeoutError("fingerprint budget exceeded")
        return rem

    try:
        diff_parts: list[bytes] = []
        if result["head"]:
            rc, out, _ = _run(
                ["git", "-C", repo, "diff", "--binary", "--no-ext-diff", "--no-color", "--no-renames", "HEAD"],
                repo, remaining(), text=False, env=env,
            )
            if rc != 0 or not isinstance(out, bytes):
                raise RuntimeError("git diff failed")
            diff_parts.append(hashlib.sha256(out).digest())
        else:
            rc, out, _ = _run(
                ["git", "-C", repo, "diff", "--binary", "--no-ext-diff", "--no-color", "--no-renames", "--cached"],
                repo, remaining(), text=False, env=env,
            )
            if rc != 0 or not isinstance(out, bytes):
                # Unborn repositories: fall back to hashing the empty staged diff.
                out = b""
            diff_parts.append(hashlib.sha256(out).digest())
            rc, out, _ = _run(
                ["git", "-C", repo, "diff", "--binary", "--no-ext-diff", "--no-color", "--no-renames"],
                repo, remaining(), text=False, env=env,
            )
            if rc != 0 or not isinstance(out, bytes):
                raise RuntimeError("git diff failed")
            diff_parts.append(hashlib.sha256(out).digest())

        rc, out, _ = _run(
            ["git", "-C", repo, "ls-files", "--others", "--exclude-standard", "-z"],
            repo, remaining(), text=False, env=env,
        )
        if rc != 0 or not isinstance(out, bytes):
            raise RuntimeError("git ls-files failed")
        untracked = sorted(p.decode("utf-8", "replace") for p in out.split(b"\0") if p)
        u = hashlib.sha256()
        total_size = 0
        count = 0
        max_files = 200
        max_bytes = 32 * 1024 * 1024
        for rel in untracked:
            remaining()
            full = os.path.join(repo, rel)
            try:
                st = os.lstat(full)
            except OSError:
                continue
            if stat.S_ISLNK(st.st_mode):
                try:
                    target = os.readlink(full)
                except OSError:
                    target = ""
                u.update(b"L\0" + rel.encode("utf-8", "replace") + b"\0" + target.encode("utf-8", "replace") + b"\0")
                continue
            if not stat.S_ISREG(st.st_mode):
                continue
            count += 1
            if count > max_files or total_size + st.st_size > max_bytes:
                truncated = True
                u.update(
                    b"T\0" + rel.encode("utf-8", "replace") + b"\0"
                    + str(st.st_size).encode() + b"\0" + str(st.st_mtime_ns).encode() + b"\0"
                )
                continue
            total_size += st.st_size
            try:
                body_digest = _git_read_file_digest(full)
            except OSError:
                body_digest = b""
            u.update(b"F\0" + rel.encode("utf-8", "replace") + b"\0" + body_digest + b"\0")

        h = hashlib.sha256()
        h.update(b"diff\0")
        for part in diff_parts:
            h.update(part)
        h.update(b"\0untracked\0" + u.digest())
        result["dirty_fingerprint"] = "sha256:" + h.hexdigest()
        result["dirty_fingerprint_status"] = "truncated" if truncated else "ok"
        return result
    except Exception:
        result["dirty_fingerprint"] = None
        result["dirty_fingerprint_status"] = "unavailable"
        return result


def _rewind_list(args: list[str], cwd: str, timeout: float = 1.5) -> list[dict[str, Any]]:
    rc, out, err = _run([rewind_bin(), "list", *args, "--json"], cwd, timeout, text=True)
    if rc != 0:
        raise EvolveError(str(err).strip() or f"rewind list exited with {rc}")
    try:
        data = json.loads(out)
    except Exception as exc:
        raise EvolveError(f"invalid rewind JSON: {exc}") from exc
    if not isinstance(data, list):
        raise EvolveError("rewind list returned non-list JSON")
    return [d for d in data if isinstance(d, dict)]


def rewind_session_info(session_id: str | None, cwd: str | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {
        "available": False,
        "last_checkpoint": None,
        "last_ts": None,
        "paths": [],
        "path_count": 0,
        "checkpoint_count": 0,
    }
    if not session_id:
        return out
    try:
        items = _rewind_list(["--session", str(session_id), "--limit", "200"], cwd or os.getcwd())
    except Exception:
        return out
    out["available"] = True
    out["checkpoint_count"] = len(items)
    seen: set[str] = set()
    paths: list[str] = []
    last_id = None
    last_ts = None
    for item in items:
        cid = item.get("id")
        if isinstance(cid, int) and (last_id is None or cid > last_id):
            last_id = cid
            ts = item.get("ts")
            last_ts = float(ts) if isinstance(ts, (int, float)) else None
        for p in item.get("paths") or []:
            if isinstance(p, str) and p not in seen:
                seen.add(p)
                paths.append(p)
    out["last_checkpoint"] = last_id
    out["last_ts"] = last_ts
    out["paths"] = paths[:50]
    out["path_count"] = len(paths)
    return out


def rewind_project_latest(project_root: str) -> dict[str, Any] | None:
    """Latest rewind checkpoint touching project_root, or None (best effort)."""
    try:
        items = _rewind_list(["--path", project_root, "--limit", "1"], project_root)
    except Exception:
        return None
    if not items:
        return None
    item = items[0]
    ts = item.get("ts")
    return {"id": item.get("id"), "ts": float(ts) if isinstance(ts, (int, float)) else None}


# --------------------------------------------------------------------------- memo integration / sync outbox


def _memo_pref_list(cwd: str, timeout: float = 2.0) -> list[dict[str, Any]]:
    rc, out, err = _run([memo_bin(), "pref", "list", "--json", "--cwd", cwd], cwd, timeout, text=True)
    if rc != 0:
        raise EvolveError(str(err).strip() or f"memo pref list exited with {rc}")
    try:
        data = json.loads(out)
    except Exception as exc:
        raise EvolveError(f"invalid memo JSON: {exc}") from exc
    if isinstance(data, dict):
        prefs = data.get("preferences") or []
    elif isinstance(data, list):
        prefs = data
    else:
        prefs = []
    return [p for p in prefs if isinstance(p, dict)]


def _matching_prefs(prefs: list[dict[str, Any]], desired: dict[str, Any]) -> list[dict[str, Any]]:
    key = desired.get("key")
    scope = desired.get("scope")
    root = desired.get("project_root")
    root_real = os.path.realpath(str(root)) if root else None
    out: list[dict[str, Any]] = []
    for p in prefs:
        if p.get("key") != key or p.get("scope") != scope:
            continue
        if scope == "project" and root_real:
            pr = p.get("project_root")
            if pr and os.path.realpath(str(pr)) != root_real:
                continue
        out.append(p)
    return out


def _desired_satisfied(prefs: list[dict[str, Any]], desired: dict[str, Any]) -> bool:
    matches = _matching_prefs(prefs, desired)
    text = desired.get("text")
    if text is None:
        return len(matches) == 0
    want = _norm_ws(text)
    return any(_norm_ws(p.get("body", "")) == want for p in matches)


def enqueue_sync_op(conn: sqlite3.Connection, op_key: str, action: str,
                    payload: dict[str, Any], desired_state: dict[str, Any],
                    ts: float | None = None) -> sqlite3.Row:
    """Insert (or reuse) an idempotent memo sync operation. Caller owns the transaction."""
    if action not in ("pref_set", "pref_remove"):
        raise EvolveError(f"unsupported sync action {action!r}")
    ts = ts if ts is not None else now_ts()
    conn.execute(
        "INSERT OR IGNORE INTO sync_operations(op_key,target,action,payload_json,desired_state_json,status,attempts,created_ts,updated_ts)"
        " VALUES(?,?,?,?,?,?,?,?,?)",
        (op_key, "memo", action,
         json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
         json.dumps(desired_state, ensure_ascii=False, separators=(",", ":")),
         "pending", 0, ts, ts),
    )
    row = conn.execute("SELECT * FROM sync_operations WHERE op_key=?", (op_key,)).fetchone()
    if row is None:
        raise EvolveError("failed to enqueue sync operation")
    return row


def _memo_apply_op(op: sqlite3.Row, payload: dict[str, Any], desired: dict[str, Any], cwd: str,
                   timeout: float = 10.0) -> tuple[int, str, str]:
    action = op["action"]
    key = str(desired.get("key") or payload.get("key") or "")
    scope = str(desired.get("scope") or payload.get("scope") or "global")
    project_root = desired.get("project_root") or payload.get("project_root")
    if action == "pref_set":
        text = desired.get("text")
        if text is None:
            return 1, "", "pref_set desired text is null"
        args = [memo_bin(), "pref", "set", key, str(text), "--json"]
        if scope == "project":
            args += ["--project", "--cwd", os.path.realpath(str(project_root)) if project_root else cwd]
        else:
            args += ["--cwd", os.path.realpath(str(project_root)) if project_root else cwd]
    else:
        args = [memo_bin(), "pref", "remove", key, "--json"]
        if scope == "project":
            args += ["--scope", "project", "--cwd", os.path.realpath(str(project_root)) if project_root else cwd]
        elif scope == "global":
            args += ["--scope", "global", "--cwd", os.path.realpath(str(project_root)) if project_root else cwd]
        else:
            args += ["--cwd", os.path.realpath(str(project_root)) if project_root else cwd]
    rc, out, err = _run(args, cwd, timeout, text=True)
    return rc, str(out or ""), str(err or "")


def sync_summary(conn: sqlite3.Connection) -> dict[str, int]:
    counts = {s: 0 for s in ("pending", "applied", "failed", "reconciled")}
    for row in conn.execute("SELECT status, COUNT(*) AS n FROM sync_operations GROUP BY status"):
        if row["status"] in counts:
            counts[row["status"]] = int(row["n"])
    return counts


def _apply_sync_local(conn: sqlite3.Connection, op: sqlite3.Row, payload: dict[str, Any],
                      desired: dict[str, Any], status: str, ts: float) -> None:
    """Reflect a sync result onto the local lesson row that enqueued this operation."""
    try:
        lesson_id = int(payload.get("lesson_id"))
    except (TypeError, ValueError):
        return
    row = conn.execute("SELECT id FROM lessons WHERE id=?", (lesson_id,)).fetchone()
    if row is None:
        return
    action = op["action"]
    key = desired.get("key") or payload.get("key")
    if status in ("applied", "reconciled"):
        if action == "pref_set":
            conn.execute(
                "UPDATE lessons SET memo_key=?, memo_sync_state=?, updated_ts=? WHERE id=?",
                (key, status, ts, lesson_id),
            )
        else:
            conn.execute(
                "UPDATE lessons SET memo_key=NULL, memo_id=NULL, memo_sync_state=?, updated_ts=? WHERE id=?",
                (status, ts, lesson_id),
            )
    elif status == "failed":
        if action == "pref_set":
            conn.execute(
                "UPDATE lessons SET memo_key=COALESCE(?, memo_key), memo_sync_state='failed', updated_ts=?"
                " WHERE id=?",
                (key, ts, lesson_id),
            )
        else:
            conn.execute(
                "UPDATE lessons SET memo_sync_state='failed', updated_ts=? WHERE id=?",
                (ts, lesson_id),
            )


def run_sync(conn: sqlite3.Connection, *, force: bool = False, check: bool = False,
             cwd: str | None = None, now: float | None = None) -> dict[str, Any]:
    """Process pending/failed memo ops idempotently and reconcile by reading memo state."""
    now = now if now is not None else now_ts()
    backoff_raw = get_setting(conn, "sync.retry_backoff_seconds", default=DEFAULT_SYNC_BACKOFF)
    if isinstance(backoff_raw, list) and backoff_raw and all(isinstance(x, (int, float)) for x in backoff_raw):
        backoff = [max(0.0, float(x)) for x in backoff_raw]
    else:
        backoff = [float(x) for x in DEFAULT_SYNC_BACKOFF]

    summary: dict[str, Any] = {
        "processed": 0, "applied": 0, "reconciled": 0, "failed": 0, "skipped": 0,
        "ops": [], "drift": [],
    }

    if check:
        rows = conn.execute(
            "SELECT * FROM sync_operations WHERE status IN ('applied','reconciled') ORDER BY id"
        ).fetchall()
        for op in rows:
            payload = _loads_json(op["payload_json"], {})
            desired = _loads_json(op["desired_state_json"], {})
            base_cwd = desired.get("project_root") or cwd or os.getcwd()
            try:
                prefs = _memo_pref_list(str(base_cwd))
            except EvolveError as exc:
                summary["drift"].append({"id": op["id"], "op_key": op["op_key"], "error": str(exc)})
                continue
            if not _desired_satisfied(prefs, desired if isinstance(desired, dict) else {}):
                summary["drift"].append({
                    "id": op["id"], "op_key": op["op_key"], "action": op["action"],
                    "reason": "memo state does not match desired_state",
                })
        summary["ok"] = not summary["drift"]
        return summary

    rows = conn.execute(
        "SELECT * FROM sync_operations WHERE status IN ('pending','failed') ORDER BY id"
    ).fetchall()
    for op in rows:
        op = conn.execute("SELECT * FROM sync_operations WHERE id=?", (op["id"],)).fetchone()
        if op is None or op["status"] not in ("pending", "failed"):
            continue
        if op["status"] == "failed" and not force and op["next_retry_ts"] is not None and float(op["next_retry_ts"]) > now:
            summary["skipped"] += 1
            summary["ops"].append({"id": op["id"], "op_key": op["op_key"], "status": op["status"], "skipped": True})
            continue
        payload = _loads_json(op["payload_json"], {})
        desired = _loads_json(op["desired_state_json"], {})
        if not isinstance(payload, dict) or not isinstance(desired, dict) or not desired.get("key"):
            err_msg = "invalid sync operation payload"
            with write_txn(conn):
                conn.execute(
                    "UPDATE sync_operations SET status='failed', attempts=attempts+1, last_error=?, updated_ts=? WHERE id=?",
                    (err_msg, now, op["id"]),
                )
            summary["processed"] += 1
            summary["failed"] += 1
            summary["ops"].append({"id": op["id"], "op_key": op["op_key"], "status": "failed", "error": err_msg})
            continue

        summary["processed"] += 1
        base_cwd = str(desired.get("project_root") or payload.get("project_root") or cwd or os.getcwd())

        # 1) Reconcile against memo's actual state before writing (safe after crashes).
        try:
            prefs = _memo_pref_list(base_cwd)
        except EvolveError as exc:
            err_msg = sanitize_text(str(exc), 500, collapse=True)
            attempts = int(op["attempts"]) + 1
            delay = backoff[min(attempts - 1, len(backoff) - 1)]
            with write_txn(conn):
                conn.execute(
                    "UPDATE sync_operations SET status='failed', attempts=?, last_error=?, next_retry_ts=?, updated_ts=?"
                    " WHERE id=?",
                    (attempts, err_msg, now + delay, now, op["id"]),
                )
                _apply_sync_local(conn, op, payload, desired, "failed", now)
            summary["failed"] += 1
            summary["ops"].append({"id": op["id"], "op_key": op["op_key"], "status": "failed",
                                   "attempts": attempts, "error": err_msg})
            continue

        if _desired_satisfied(prefs, desired):
            attempts = int(op["attempts"]) + 1
            with write_txn(conn):
                conn.execute(
                    "UPDATE sync_operations SET status='reconciled', attempts=?, last_error=NULL, next_retry_ts=NULL,"
                    " applied_ts=COALESCE(applied_ts,?), updated_ts=? WHERE id=?",
                    (attempts, now, now, op["id"]),
                )
                _apply_sync_local(conn, op, payload, desired, "reconciled", now)
            summary["reconciled"] += 1
            summary["ops"].append({"id": op["id"], "op_key": op["op_key"], "status": "reconciled", "attempts": attempts})
            continue

        # 2) Apply via memo CLI.
        rc, out, err = _memo_apply_op(op, payload, desired, base_cwd)
        attempts = int(op["attempts"]) + 1
        if rc == 0:
            with write_txn(conn):
                conn.execute(
                    "UPDATE sync_operations SET status='applied', attempts=?, last_error=NULL, next_retry_ts=NULL,"
                    " applied_ts=?, updated_ts=? WHERE id=?",
                    (attempts, now, now, op["id"]),
                )
                _apply_sync_local(conn, op, payload, desired, "applied", now)
            summary["applied"] += 1
            summary["ops"].append({"id": op["id"], "op_key": op["op_key"], "status": "applied", "attempts": attempts})
            continue

        combined = (str(err) + "\n" + str(out)).strip()
        if op["action"] == "pref_remove" and "no active preference" in combined.lower():
            with write_txn(conn):
                conn.execute(
                    "UPDATE sync_operations SET status='reconciled', attempts=?, last_error=NULL, next_retry_ts=NULL,"
                    " applied_ts=COALESCE(applied_ts,?), updated_ts=? WHERE id=?",
                    (attempts, now, now, op["id"]),
                )
                _apply_sync_local(conn, op, payload, desired, "reconciled", now)
            summary["reconciled"] += 1
            summary["ops"].append({"id": op["id"], "op_key": op["op_key"], "status": "reconciled", "attempts": attempts})
            continue

        err_msg = sanitize_text(combined or f"memo exited with code {rc}", 500, collapse=True)
        delay = backoff[min(attempts - 1, len(backoff) - 1)]
        with write_txn(conn):
            conn.execute(
                "UPDATE sync_operations SET status='failed', attempts=?, last_error=?, next_retry_ts=?, updated_ts=?"
                " WHERE id=?",
                (attempts, err_msg, now + delay, now, op["id"]),
            )
            _apply_sync_local(conn, op, payload, desired, "failed", now)
        summary["failed"] += 1
        summary["ops"].append({"id": op["id"], "op_key": op["op_key"], "status": "failed",
                               "attempts": attempts, "error": err_msg})
    return summary


# --------------------------------------------------------------------------- identity / project / sessions


def identity_dict(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "identity_id": row["identity_id"],
        "name": row["name"],
        "owner": row["owner"],
        "version": int(row["version"]),
        "properties": _loads_json(row["properties_json"], dict(DEFAULT_IDENTITY_PROPERTIES)),
    }


def get_identity(conn: sqlite3.Connection, identity_id: str = PRIMARY_IDENTITY) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM identities WHERE identity_id=?", (identity_id,)).fetchone()
    if row is None:
        ts = now_ts()
        conn.execute(
            "INSERT INTO identities(identity_id,name,owner,version,properties_json,created_ts,updated_ts)"
            " VALUES(?,?,?,?,?,?,?)",
            (identity_id, "Evolve", "reio", 1, json.dumps(DEFAULT_IDENTITY_PROPERTIES), ts, ts),
        )
        row = conn.execute("SELECT * FROM identities WHERE identity_id=?", (identity_id,)).fetchone()
    return row


def ensure_project(conn: sqlite3.Connection, cwd: str | None, ts: float | None = None) -> sqlite3.Row:
    ts = ts if ts is not None else now_ts()
    root = resolve_project_root(cwd)
    name = os.path.basename(root.rstrip(os.sep)) or root
    row = conn.execute("SELECT * FROM projects WHERE root=?", (root,)).fetchone()
    if row is not None:
        conn.execute("UPDATE projects SET last_seen_ts=? WHERE id=?", (ts, row["id"]))
        return conn.execute("SELECT * FROM projects WHERE id=?", (row["id"],)).fetchone()
    conn.execute(
        "INSERT INTO projects(root,name,first_seen_ts,last_seen_ts) VALUES(?,?,?,?)",
        (root, name, ts, ts),
    )
    return conn.execute("SELECT * FROM projects WHERE root=?", (root,)).fetchone()


def find_project(conn: sqlite3.Connection, cwd: str | None) -> sqlite3.Row | None:
    root = resolve_project_root(cwd)
    return conn.execute("SELECT * FROM projects WHERE root=?", (root,)).fetchone()


def get_session(conn: sqlite3.Connection, session_id: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM sessions WHERE id=?", (session_id,)).fetchone()


def ensure_session(conn: sqlite3.Connection, session_id: str, project_id: int,
                   ts: float | None = None, identity_id: str = PRIMARY_IDENTITY) -> sqlite3.Row:
    ts = ts if ts is not None else now_ts()
    row = get_session(conn, session_id)
    if row is not None:
        conn.execute("UPDATE sessions SET updated_ts=? WHERE id=?", (ts, session_id))
        return get_session(conn, session_id)
    get_identity(conn, identity_id)
    conn.execute(
        "INSERT INTO sessions(id,project_id,identity_id,status,created_ts,updated_ts)"
        " VALUES(?,?,?,?,?,?)",
        (session_id, project_id, identity_id, "active", ts, ts),
    )
    return get_session(conn, session_id)


def session_dict(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    d["signals"] = _loads_json(d.pop("task_signals_json", "{}"), {})
    manual_raw = d.pop("manual_json", None)
    d["manual"] = _loads_json(manual_raw, {}) if manual_raw is not None else None
    return d


def session_count_snapshots(conn: sqlite3.Connection, session_id: str) -> int:
    return int(conn.execute("SELECT COUNT(*) AS n FROM session_snapshots WHERE session_id=?", (session_id,)).fetchone()["n"])


# --------------------------------------------------------------------------- workstreams


def workstream_dict(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": int(row["id"]),
        "project_id": int(row["project_id"]),
        "key": row["key"],
        "name": row["name"],
        "objective": row["objective"] or "",
        "status": row["status"],
        "next_action": row["next_action"],
        "last_session_id": row["last_session_id"],
        "last_snapshot_id": row["last_snapshot_id"],
        "created_ts": row["created_ts"],
        "updated_ts": row["updated_ts"],
        "completed_ts": row["completed_ts"],
    }


def find_workstream(conn: sqlite3.Connection, project_id: int, key: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM workstreams WHERE project_id=? AND key=?",
        (project_id, str(key).strip().lower()),
    ).fetchone()


def active_workstreams(conn: sqlite3.Connection, project_id: int) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM workstreams WHERE project_id=? AND status='active' ORDER BY updated_ts DESC, id DESC",
        (project_id,),
    ).fetchall()


def _norm_phrase(text: Any) -> str:
    """Lowercase, diacritic-stripped text retaining word boundaries (for explicit key/name matches)."""
    norm = unicodedata.normalize("NFKD", str(text or ""))
    norm = "".join(ch for ch in norm if not unicodedata.combining(ch)).lower()
    return _collapse(norm)


def _phrase_present(haystack_norm: str, phrase: str) -> bool:
    p = _norm_phrase(phrase)
    if not p or not haystack_norm:
        return False
    return re.search(r"(?<![a-z0-9])" + re.escape(p) + r"(?![a-z0-9])", haystack_norm) is not None


def match_workstream(conn: sqlite3.Connection, ws: sqlite3.Row, query: str) -> tuple[int, set[str], bool]:
    """Return (score, matched_meaningful_tokens, exact_key_or_name_phrase)."""
    q = tokenize(query)
    key_name = tokenize(f"{ws['key']} {ws['name']}")
    objective = tokenize(ws["objective"] or "")
    next_action = tokenize(ws["next_action"] or "")
    title_tokens: set[str] = set()
    titles = conn.execute(
        "SELECT title FROM sessions WHERE workstream_id=? AND title IS NOT NULL ORDER BY updated_ts DESC LIMIT 3",
        (ws["id"],),
    ).fetchall()
    for r in titles:
        title_tokens |= tokenize(r["title"] or "")
    matched = q & (key_name | objective | next_action | title_tokens)
    q_norm = _norm_phrase(query)
    exact = _phrase_present(q_norm, ws["key"]) or _phrase_present(q_norm, ws["name"])
    score = (
        len(q & key_name) * 3
        + len(q & objective) * 2
        + len(q & next_action) * 2
        + len(q & title_tokens) * 1
        + (10 if exact else 0)
    )
    return score, matched, exact


def score_workstream(conn: sqlite3.Connection, ws: sqlite3.Row, query: str) -> int:
    return match_workstream(conn, ws, query)[0]


def _reconcile_workstream_pointers(conn: sqlite3.Connection, workstream_id: int, now: float) -> None:
    """Rebuild denormalised last_session/last_snapshot/next_action from the workstream's actual snapshots."""
    latest = conn.execute(
        "SELECT id, session_id, next_action FROM session_snapshots WHERE workstream_id=?"
        " ORDER BY has_plan DESC, ts DESC, id DESC LIMIT 1",
        (workstream_id,),
    ).fetchone()
    if latest is not None:
        conn.execute(
            "UPDATE workstreams SET last_snapshot_id=?, last_session_id=?,"
            " next_action=COALESCE(?, next_action), updated_ts=? WHERE id=?",
            (int(latest["id"]), latest["session_id"], latest["next_action"], now, workstream_id),
        )
    else:
        conn.execute(
            "UPDATE workstreams SET last_snapshot_id=NULL, last_session_id=NULL, updated_ts=? WHERE id=?",
            (now, workstream_id),
        )


def _reassign_session_workstream(conn: sqlite3.Connection, session_id: str, new_ws_id: int,
                                 old_ws_id: int | None, now: float) -> None:
    """Move a session (and its snapshots) to a workstream and repair both workstreams' pointers.

    Called whenever a session is attached/reassigned, including auto-attach: any earlier
    snapshots of this session (e.g. a periodic snapshot taken before the agent created the
    new workstream) belong to the session's chosen workstream, not to the old one.
    """
    affected: set[int] = set()
    if old_ws_id is not None and int(old_ws_id) != int(new_ws_id):
        affected.add(int(old_ws_id))
    # All snapshots of this session belong to the session's chosen workstream. This also repairs
    # historical snapshots that were recorded under a previously (wrongly) attached workstream.
    rows = conn.execute(
        "SELECT DISTINCT workstream_id FROM session_snapshots WHERE session_id=? AND workstream_id IS NOT NULL",
        (session_id,),
    ).fetchall()
    for r in rows:
        if r["workstream_id"] is not None and int(r["workstream_id"]) != int(new_ws_id):
            affected.add(int(r["workstream_id"]))
    conn.execute(
        "UPDATE session_snapshots SET workstream_id=?"
        " WHERE session_id=? AND (workstream_id IS NULL OR workstream_id != ?)",
        (int(new_ws_id), session_id, int(new_ws_id)),
    )
    for old_id in affected:
        _reconcile_workstream_pointers(conn, old_id, now)
    _reconcile_workstream_pointers(conn, int(new_ws_id), now)


def migrate_session_to_project(conn: sqlite3.Connection, session_id: str, new_project_id: int,
                               now: float | None = None, *,
                               target_workstream_id: int | None = None) -> dict[str, Any] | None:
    """Move a session (and its project-scoped trace) to another project.

    Called when OpenCode reports a new session directory, or when an explicit
    attach/create binds a session to a workstream in another project. Returns
    migration details, or None when the session was already in the target project.
    Caller owns the transaction and must ensure the target project exists.
    """
    now = now if now is not None else now_ts()
    sess = get_session(conn, session_id)
    if sess is None:
        return None
    old_pid = int(sess["project_id"])
    new_pid = int(new_project_id)
    if old_pid == new_pid:
        return None
    old_ws = int(sess["workstream_id"]) if sess["workstream_id"] is not None else None
    new_ws = int(target_workstream_id) if target_workstream_id is not None else None
    if new_ws is not None:
        ws = conn.execute("SELECT * FROM workstreams WHERE id=?", (new_ws,)).fetchone()
        if ws is None or int(ws["project_id"]) != new_pid:
            raise EvolveError("target workstream does not belong to target project")
    snap_ws_ids = {
        int(r["workstream_id"]) for r in conn.execute(
            "SELECT DISTINCT workstream_id FROM session_snapshots"
            " WHERE session_id=? AND workstream_id IS NOT NULL", (session_id,)
        ).fetchall()
    }
    old_ws_ids = set(snap_ws_ids)
    if old_ws is not None:
        old_ws_ids.add(old_ws)
    lesson_ids = {
        int(r["lesson_id"]) for r in conn.execute(
            "SELECT DISTINCT lesson_id FROM lesson_evidence WHERE session_id=?", (session_id,)
        ).fetchall()
    }
    conn.execute(
        "UPDATE sessions SET project_id=?, workstream_id=?, updated_ts=? WHERE id=?",
        (new_pid, new_ws, now, session_id),
    )
    cur_snap = conn.execute(
        "UPDATE session_snapshots SET project_id=?, workstream_id=? WHERE session_id=?",
        (new_pid, new_ws, session_id),
    )
    cur_events = conn.execute("UPDATE events SET project_id=? WHERE session_id=?", (new_pid, session_id))
    cur_tel = conn.execute("UPDATE telemetry SET project_id=? WHERE session_id=?", (new_pid, session_id))
    cur_fb = conn.execute(
        "UPDATE feedback SET project_id=?, workstream_id=? WHERE session_id=?",
        (new_pid, new_ws, session_id),
    )
    cur_eval = conn.execute(
        "UPDATE evaluations SET project_id=?, workstream_id=? WHERE session_id=?",
        (new_pid, new_ws, session_id),
    )
    cur_dec = conn.execute(
        "UPDATE decisions SET project_id=?, workstream_id=? WHERE session_id=?",
        (new_pid, new_ws, session_id),
    )
    cur_ev = conn.execute(
        "UPDATE lesson_evidence SET project_id=? WHERE session_id=?", (new_pid, session_id)
    )
    for lid in lesson_ids:
        _recount_lesson(conn, lid, now)
    for wsid in old_ws_ids:
        if conn.execute("SELECT 1 FROM workstreams WHERE id=?", (wsid,)).fetchone() is not None:
            _reconcile_workstream_pointers(conn, wsid, now)
    if new_ws is not None:
        _reconcile_workstream_pointers(conn, new_ws, now)
    info = {
        "migrated": True,
        "session_id": session_id,
        "from_project_id": old_pid,
        "to_project_id": new_pid,
        "from_workstream_id": old_ws,
        "to_workstream_id": new_ws,
        "snapshots_moved": int(cur_snap.rowcount or 0),
        "events_moved": int(cur_events.rowcount or 0),
        "telemetry_moved": int(cur_tel.rowcount or 0),
        "feedback_moved": int(cur_fb.rowcount or 0),
        "evaluations_moved": int(cur_eval.rowcount or 0),
        "decisions_moved": int(cur_dec.rowcount or 0),
        "lesson_evidence_moved": int(cur_ev.rowcount or 0),
    }
    insert_event(conn, "session.migrated", {k: v for k, v in info.items() if k != "migrated"},
                 session_id=session_id, project_id=new_pid, ts=now)
    return info


def _migration_line(info: dict[str, Any]) -> str:
    return (
        f"migrated session {info['session_id']} from project #{info['from_project_id']} to "
        f"project #{info['to_project_id']} (snapshots={info['snapshots_moved']}, "
        f"events={info['events_moved']}, telemetry={info['telemetry_moved']}, "
        f"decisions={info['decisions_moved']}, feedback={info['feedback_moved']}, "
        f"evaluations={info['evaluations_moved']}, lesson_evidence={info['lesson_evidence_moved']})"
    )


def _pick_workstream_for_context(conn: sqlite3.Connection, project_id: int, session_row: sqlite3.Row,
                                 mode: str, query: str, now: float) -> dict[str, Any]:
    """Resolve/attach a workstream for a context request.

    Returns {workstream: row|None, candidates: [row], auto: bool, attached: bool}.
    Caller runs inside a write transaction.
    """
    ws_row = None
    if session_row["workstream_id"] is not None:
        ws_row = conn.execute(
            "SELECT * FROM workstreams WHERE id=? AND project_id=?",
            (session_row["workstream_id"], project_id),
        ).fetchone()
        if ws_row is not None:
            return {"workstream": ws_row, "candidates": [], "auto": False, "attached": True}

    active = active_workstreams(conn, project_id)
    if not active:
        return {"workstream": None, "candidates": [], "auto": False, "attached": False}

    if mode == "first":
        scored = []
        for ws in active:
            score, matched, exact = match_workstream(conn, ws, query)
            scored.append((score, matched, exact, ws))
        top = max(scored, key=lambda item: (item[0], item[3]["updated_ts"], item[3]["id"]))
        top_score, top_matched, top_exact, top_ws = top
        scores = sorted((item[0] for item in scored), reverse=True)
        second = scores[1] if len(scores) > 1 else 0
        # Auto-attach needs either an explicit key/name phrase or at least two distinct
        # meaningful tokens AND a clear lead over the runner-up. A single generic word
        # (e.g. "add" in another workstream's objective) must never auto-attach.
        strong_enough = top_exact or len(top_matched) >= 2
        if top_score >= 2 and top_score > second and strong_enough:
            ws = top_ws
            old_ws_id = session_row["workstream_id"]
            conn.execute(
                "UPDATE sessions SET workstream_id=?, updated_ts=? WHERE id=?",
                (ws["id"], now, session_row["id"]),
            )
            _reassign_session_workstream(conn, session_row["id"], int(ws["id"]),
                                         int(old_ws_id) if old_ws_id is not None else None, now)
            return {"workstream": ws, "candidates": [], "auto": True, "attached": True}

    # Ambiguous / no query match (or compaction on an unassigned session).
    candidates = list(active[:3])
    return {"workstream": None, "candidates": candidates, "auto": False, "attached": False}


# --------------------------------------------------------------------------- snapshots


def snapshot_dict(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": int(row["id"]),
        "session_id": row["session_id"],
        "project_id": int(row["project_id"]),
        "workstream_id": row["workstream_id"],
        "has_plan": bool(row["has_plan"]) if "has_plan" in row.keys() else False,
        "ts": row["ts"],
        "trigger": row["trigger"],
        "source": row["source"],
        "objective": row["objective"],
        "state": _loads_json(row["state_json"], {}),
        "next_action": row["next_action"],
        "decisions": _loads_json(row["decisions_json"], []),
        "git_branch": row["git_branch"],
        "git_commit": row["git_commit"],
        "working_tree_clean": None if row["working_tree_clean"] is None else bool(row["working_tree_clean"]),
        "dirty_files": _loads_json(row["dirty_files_json"], []),
        "dirty_fingerprint": row["dirty_fingerprint"],
        "dirty_fingerprint_status": row["dirty_fingerprint_status"],
        "rewind_last_checkpoint": row["rewind_last_checkpoint"],
        "rewind_paths": _loads_json(row["rewind_paths_json"], []),
        "rewind_path_count": int(row["rewind_path_count"]),
        "tool_counts": _loads_json(row["tool_counts_json"], {}),
        "tool_errors": int(row["tool_errors"]),
        "content_hash": row["content_hash"],
        "note": row["note"],
        "created_ts": row["created_ts"],
    }


def latest_snapshot_for_session(conn: sqlite3.Connection, session_id: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM session_snapshots WHERE session_id=? ORDER BY ts DESC, id DESC LIMIT 1",
        (session_id,),
    ).fetchone()


def latest_snapshot_for_workstream(conn: sqlite3.Connection, workstream_id: int,
                                   exclude_session: str | None = None) -> sqlite3.Row | None:
    """Latest planful snapshot of the workstream (snapshots without manual state/todos are ignored)."""
    if exclude_session:
        return conn.execute(
            "SELECT * FROM session_snapshots WHERE workstream_id=? AND session_id!=?"
            " ORDER BY has_plan DESC, ts DESC, id DESC LIMIT 1",
            (workstream_id, exclude_session),
        ).fetchone()
    return conn.execute(
        "SELECT * FROM session_snapshots WHERE workstream_id=?"
        " ORDER BY has_plan DESC, ts DESC, id DESC LIMIT 1",
        (workstream_id,),
    ).fetchone()


def latest_planful_snapshot_for_session(conn: sqlite3.Connection, session_id: str) -> sqlite3.Row | None:
    """Latest snapshot of a session that actually carries manual state or todo data."""
    return conn.execute(
        "SELECT * FROM session_snapshots WHERE session_id=? AND has_plan=1"
        " ORDER BY ts DESC, id DESC LIMIT 1",
        (session_id,),
    ).fetchone()


def _derive_snapshot_fields(session_row: sqlite3.Row, digest: dict[str, Any]) -> dict[str, Any]:
    messages = digest.get("messages") if isinstance(digest.get("messages"), dict) else {}
    first_user = messages.get("firstUser") if isinstance(messages.get("firstUser"), str) else ""
    last_user = messages.get("lastUser") if isinstance(messages.get("lastUser"), str) else ""
    title = digest.get("title") if isinstance(digest.get("title"), str) else ""
    manual = _loads_json(session_row["manual_json"], {}) if session_row["manual_json"] else {}
    if not isinstance(manual, dict):
        manual = {}

    obj_raw = manual.get("objective")
    if not isinstance(obj_raw, str) or not obj_raw.strip():
        obj_raw = session_row["objective"] or first_user or title or session_row["title"] or ""
    objective = sanitize_text(obj_raw, 200, collapse=True)

    raw_todos = digest.get("todos")
    todos = raw_todos if isinstance(raw_todos, list) else None
    derived_completed: list[str] = []
    derived_pending: list[str] = []
    if todos is not None:
        for item in todos:
            if not isinstance(item, dict):
                continue
            content = sanitize_text(item.get("content") or item.get("title") or "", 200, collapse=True)
            if not content:
                continue
            status = str(item.get("status") or "").strip().lower()
            if status in ("completed", "done"):
                derived_completed.append(content)
            elif status in ("cancelled", "canceled"):
                continue
            else:
                derived_pending.append(content)
        derived_completed = derived_completed[:20]
        derived_pending = derived_pending[:20]

    state: dict[str, list[str]] = {}
    for key, derived in (("completed", derived_completed), ("pending", derived_pending), ("blocked", [])):
        manual_val = manual.get(key)
        if isinstance(manual_val, list):
            state[key] = [
                sanitize_text(str(x), 200, collapse=True)
                for x in manual_val[:20] if str(x).strip()
            ]
        elif todos is not None:
            state[key] = list(derived)

    next_raw = manual.get("next_action")
    if not isinstance(next_raw, str) or not next_raw.strip():
        pending_items = state.get("pending") or []
        if pending_items:
            next_raw = pending_items[0]
        elif last_user.strip():
            next_raw = last_user
        else:
            next_raw = session_row["next_action"] or ""
    next_action = sanitize_text(next_raw, 160, collapse=True)

    tool_counts_raw = digest.get("tool_counts") if isinstance(digest.get("tool_counts"), dict) else {}
    tool_counts: dict[str, int] = {}
    for i, (k, v) in enumerate(tool_counts_raw.items()):
        if i >= 50:
            break
        if isinstance(v, bool):
            continue
        if isinstance(v, (int, float)) and v >= 0:
            tool_counts[sanitize_text(str(k), 40)] = int(v)
    try:
        tool_errors = max(0, int(digest.get("tool_errors") or 0))
    except Exception:
        tool_errors = 0

    title_value = sanitize_text(title, 200, collapse=True) if isinstance(title, str) and title.strip() else None
    model_value = digest.get("model") if isinstance(digest.get("model"), dict) else None
    model_json = (json.dumps(_clean_payload_value(model_value), ensure_ascii=False, separators=(",", ":"))
                  if model_value else None)
    # A "planful" snapshot carries state the user/agent actually set (manual fields) or todo data.
    # Read-only exploration sessions (e.g. "where did we leave off?") produce snapshots without a
    # plan; those must not overwrite the workstream's last known state/pointers.
    manual_fields_present = any(k in manual for k in ("objective", "next_action", "completed", "pending", "blocked"))
    has_plan = manual_fields_present or todos is not None
    manual_next = manual.get("next_action")
    plan_next = bool(
        (isinstance(manual_next, str) and manual_next.strip())
        or any(str(x).strip() for x in (state.get("pending") or []))
    )
    return {
        "objective": objective,
        "state": state,
        "next_action": next_action,
        "tool_counts": tool_counts,
        "tool_errors": tool_errors,
        "note": sanitize_text(digest.get("note") or "", 500, collapse=True) if digest.get("note") else None,
        "title": title_value,
        "model_json": model_json,
        "has_plan": has_plan,
        "plan_next": plan_next,
    }


def write_snapshot(conn: sqlite3.Connection, session_id: str, cwd: str | None, trigger: str,
                   *, source: str = "auto", digest: dict[str, Any] | None = None,
                   note: str | None = None, ts: float | None = None) -> dict[str, Any]:
    """Create a session snapshot (or skip if content unchanged). Manages its own transaction."""
    ts = ts if ts is not None else now_ts()
    digest = dict(digest or {})
    if note is not None:
        digest["note"] = note
    if project_tracking_disabled(conn, resolve_project_root(cwd)):
        return {"skipped": "disabled", "snapshot": None, "trigger": trigger}
    with write_txn(conn):
        project = ensure_project(conn, cwd, ts)
        existing = get_session(conn, session_id)
        if existing is not None and int(existing["project_id"]) != int(project["id"]):
            # The session's directory moved to another project: carry its trace along.
            migrate_session_to_project(conn, session_id, int(project["id"]), ts)
        project_id = int(project["id"])
        session_row = ensure_session(conn, session_id, project_id, ts)
        # reactivate idle session when new work arrives (except archived)
        if session_row["status"] == "idle" and trigger not in ("deleted",):
            conn.execute("UPDATE sessions SET status='active', updated_ts=? WHERE id=?", (ts, session_id))
            session_row = get_session(conn, session_id)

        fields = _derive_snapshot_fields(session_row, digest)
        workstream_id = session_row["workstream_id"]
        git = git_info(cwd)
        rw = rewind_session_info(session_id, cwd)
        decision_rows = conn.execute(
            "SELECT id FROM decisions WHERE project_id=? AND status='active' ORDER BY updated_ts DESC, id DESC LIMIT 20",
            (project_id,),
        ).fetchall()
        decision_ids = [int(r["id"]) for r in decision_rows]

        fingerprint_data = {
            "objective": fields["objective"],
            "state": fields["state"],
            "next_action": fields["next_action"],
            "decision_ids": decision_ids,
            "workstream_id": workstream_id,
            "git": {
                "branch": git["branch"],
                "head": git["head"],
                "clean": git["working_tree_clean"],
                "dirty_fingerprint": git["dirty_fingerprint"],
                "status": git["dirty_fingerprint_status"],
            },
            "rewind": {
                "last_checkpoint": rw["last_checkpoint"],
                "paths": rw["paths"][:50],
                "path_count": rw["path_count"],
            },
            "tool_counts": fields["tool_counts"],
            "tool_errors": fields["tool_errors"],
        }
        content_hash = _sha256_text(_canonical_json(fingerprint_data))

        latest = latest_snapshot_for_session(conn, session_id)
        if latest is not None and latest["content_hash"] == content_hash:
            new_status = session_row["status"]
            ended_ts = session_row["ended_ts"]
            if trigger == "deleted":
                new_status = "archived"
                ended_ts = ts
            elif trigger in ("idle", "execution", "shutdown") and new_status == "active":
                new_status = "idle"
            conn.execute(
                "UPDATE sessions SET objective=?, next_action=?, status=?, ended_ts=?, updated_ts=?,"
                " title=COALESCE(?, title), model_json=COALESCE(?, model_json) WHERE id=?",
                (fields["objective"], fields["next_action"], new_status, ended_ts, ts,
                 fields["title"], fields["model_json"], session_id),
            )
            conn.execute(
                "INSERT INTO telemetry(ts,session_id,project_id,type,payload_json) VALUES(?,?,?,?,?)",
                (ts, session_id, project_id, "snapshot.skipped",
                 safe_payload_json({"snapshot_id": latest["id"], "trigger": trigger, "source": source})),
            )
            _update_evaluations_for_session(conn, session_id, ts, rw=rw)
            return {"skipped": "unchanged", "snapshot": snapshot_dict(latest), "trigger": trigger}

        cur = conn.execute(
            """INSERT INTO session_snapshots(
                session_id, project_id, workstream_id, has_plan, ts, trigger, source, objective, state_json,
                next_action, decisions_json, git_branch, git_commit, working_tree_clean,
                dirty_files_json, dirty_fingerprint, dirty_fingerprint_status,
                rewind_last_checkpoint, rewind_paths_json, rewind_path_count,
                tool_counts_json, tool_errors, content_hash, note, created_ts
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                session_id, project_id, workstream_id, 1 if fields["has_plan"] else 0,
                ts, trigger, source, fields["objective"],
                json.dumps(fields["state"], ensure_ascii=False),
                fields["next_action"],
                json.dumps(decision_ids, ensure_ascii=False),
                git["branch"], git["head"],
                None if git["working_tree_clean"] is None else (1 if git["working_tree_clean"] else 0),
                json.dumps(git["dirty_files"], ensure_ascii=False),
                git["dirty_fingerprint"], git["dirty_fingerprint_status"],
                rw["last_checkpoint"], json.dumps(rw["paths"], ensure_ascii=False), int(rw["path_count"]),
                json.dumps(fields["tool_counts"], ensure_ascii=False), int(fields["tool_errors"]),
                content_hash, fields["note"], ts,
            ),
        )
        snapshot_id = int(cur.lastrowid)
        new_status = session_row["status"]
        ended_ts = session_row["ended_ts"]
        if trigger == "deleted":
            new_status = "archived"
            ended_ts = ts
        elif trigger in ("idle", "execution", "shutdown") and new_status == "active":
            new_status = "idle"
        conn.execute(
            "UPDATE sessions SET objective=?, next_action=?, status=?, ended_ts=?, updated_ts=?,"
            " title=COALESCE(?, title), model_json=COALESCE(?, model_json) WHERE id=?",
            (fields["objective"], fields["next_action"], new_status, ended_ts, ts,
             fields["title"], fields["model_json"], session_id),
        )
        if workstream_id is not None and fields["has_plan"]:
            next_value = fields["next_action"] if fields["plan_next"] else None
            conn.execute(
                "UPDATE workstreams SET last_session_id=?, last_snapshot_id=?,"
                " next_action=COALESCE(?, next_action), updated_ts=? WHERE id=?",
                (session_id, snapshot_id, next_value or None, ts, workstream_id),
            )
        conn.execute(
            "INSERT INTO telemetry(ts,session_id,project_id,type,payload_json) VALUES(?,?,?,?,?)",
            (ts, session_id, project_id, "snapshot.created",
             safe_payload_json({"snapshot_id": snapshot_id, "trigger": trigger, "source": source,
                                "workstream_id": workstream_id})),
        )
        _update_evaluations_for_session(conn, session_id, ts, rw=rw)
        row = conn.execute("SELECT * FROM session_snapshots WHERE id=?", (snapshot_id,)).fetchone()
        return {"skipped": None, "snapshot": snapshot_dict(row), "trigger": trigger}


# --------------------------------------------------------------------------- trust / drift


def compute_trust(snapshot: dict[str, Any], cwd: str | None, *,
                  rewind_latest: dict[str, Any] | None = None) -> dict[str, Any]:
    """Combine git + rewind evidence into a high/medium/low trust assessment."""
    cur = git_info(cwd)
    reasons: list[str] = []
    level = "medium"
    detail = "git unavailable (unverified)"
    drift_git = False
    drift_rewind = False

    snap_head = snapshot.get("git_commit")
    snap_clean = snapshot.get("working_tree_clean")
    snap_branch = snapshot.get("git_branch")
    snap_fp = snapshot.get("dirty_fingerprint")
    snap_fp_status = snapshot.get("dirty_fingerprint_status")
    has_snap_git = snap_head is not None or snap_clean is not None

    if not cur["is_git"]:
        level = "medium"
        reasons.append("no git data")
        detail = "git unavailable (unverified)"
    elif not has_snap_git:
        level = "medium"
        reasons.append("snapshot has no git data")
        detail = "snapshot had no git data (unverified)"
    else:
        head_changed = snap_head != cur["head"]
        branch_changed = (snap_branch is not None and cur["branch"] is not None and snap_branch != cur["branch"])
        clean_changed = bool(snap_clean) != bool(cur["working_tree_clean"])
        if head_changed or branch_changed or clean_changed:
            level = "low"
            drift_git = True
            reasons.append("changed since snapshot (verify files)")
            detail = (
                f"snapshot at {_short_hash(snap_head)} "
                f"{'clean' if snap_clean else ('dirty' if snap_clean is False else 'unknown')}; "
                f"now {_short_hash(cur['head'])} "
                f"{'clean' if cur['working_tree_clean'] else 'dirty'} — verify files"
            )
        elif cur["working_tree_clean"]:
            level = "high"
            reasons.append("git verified")
            detail = f"git {_short_hash(cur['head'])} clean (matches snapshot)"
        else:
            have_both_fp = bool(
                snap_fp and cur["dirty_fingerprint"]
                and snap_fp_status == "ok" and cur["dirty_fingerprint_status"] == "ok"
            )
            if have_both_fp and snap_fp == cur["dirty_fingerprint"]:
                level = "high"
                reasons.append("git verified")
                detail = f"git {_short_hash(cur['head'])} dirty, fingerprint matches snapshot"
            elif have_both_fp:
                level = "low"
                drift_git = True
                reasons.append("working tree changed since snapshot (verify files)")
                detail = (
                    f"snapshot at {_short_hash(snap_head)} dirty, fingerprint differs from current "
                    f"working tree — verify files"
                )
            else:
                level = "medium"
                reasons.append("working tree fingerprint incomplete")
                detail = f"git {_short_hash(cur['head'])} dirty, fingerprint unverified"

    rw = rewind_latest if rewind_latest is not None else None
    if rw and snapshot.get("ts") is not None:
        try:
            if rw.get("ts") is not None and float(rw["ts"]) > float(snapshot["ts"]) + 0.001:
                drift_rewind = True
                reasons.append("new rewind checkpoint after snapshot")
                if level != "low":
                    level = "low"
                    detail = f"rewind checkpoint #{rw.get('id')} newer than snapshot — verify files"
        except Exception:
            pass

    if level == "high":
        phrase = "git verified"
    elif level == "low":
        phrase = "changed since snapshot (verify files)"
    else:
        phrase = "unverified (" + "; ".join(reasons or ["no git data"]) + ")"
    return {
        "level": level,
        "phrase": phrase,
        "detail": detail,
        "reasons": reasons,
        "drift": {"git": drift_git, "rewind": drift_rewind},
        "git_now": {
            "is_git": cur["is_git"], "branch": cur["branch"], "head": cur["head"],
            "clean": cur["working_tree_clean"], "fingerprint_status": cur["dirty_fingerprint_status"],
        },
    }


# --------------------------------------------------------------------------- context assembly


def _assemble_block(budget: int, lines: list[dict[str, Any]]) -> tuple[str, list[str], list[str]]:
    """Select lines by priority within budget; render in display order.

    lines: [{text, priority, kind: 'header'|'content', item: str, truncatable: bool}]
    Returns (block, selected_items, selected_line_texts).
    """
    open_tag = "<evolve-context>"
    close_tag = "</evolve-context>"
    base_cost = len(open_tag) + 1 + len(close_tag)  # newline before closing tag
    remaining = budget - base_cost
    if remaining <= 0:
        return "", [], []
    header_idx = [i for i, l in enumerate(lines) if l.get("kind") == "header"]
    content_idx = [i for i, l in enumerate(lines) if l.get("kind") != "header"]
    if not content_idx:
        return "", [], []
    selected: set[int] = set()
    # headers first
    for i in header_idx:
        cost = len(lines[i]["text"]) + 1
        if cost <= remaining:
            selected.add(i)
            remaining -= cost
    # select content by priority, then display order
    order = sorted(content_idx, key=lambda i: (int(lines[i].get("priority", 9)), i))
    for i in order:
        line = lines[i]
        text = line["text"]
        cost = len(text) + 1
        if cost <= remaining:
            selected.add(i)
            remaining -= cost
        elif line.get("truncatable", True) and remaining >= 12:
            text = _truncate(text, max(1, remaining - 1))
            line = {**line, "text": text}
            lines[i] = line
            selected.add(i)
            remaining -= len(text) + 1
        if remaining <= 0:
            break
    chosen = [lines[i] for i in sorted(selected)]
    if not any(l.get("kind") != "header" for l in chosen):
        return "", [], []
    body = "\n".join(l["text"] for l in chosen)
    block = f"{open_tag}\n{body}\n{close_tag}"
    items = sorted({l.get("item") for l in chosen if l.get("kind") != "header" and l.get("item")})
    return block, items, [l["text"] for l in chosen]


def _load_understanding(conn: sqlite3.Connection, project_id: int) -> dict[str, Any] | None:
    row = conn.execute("SELECT * FROM project_understanding WHERE project_id=?", (project_id,)).fetchone()
    if row is None:
        return None
    return {
        "project_id": int(row["project_id"]),
        "vision": row["vision"] or "",
        "principles": _loads_json(row["principles_json"], []),
        "priorities": _loads_json(row["priorities_json"], []),
        "current_focus": row["current_focus"],
        "open_questions": _loads_json(row["open_questions_json"], []),
        "version": int(row["version"]),
        "updated_ts": row["updated_ts"],
    }


def _understanding_line(u: dict[str, Any]) -> str:
    parts: list[str] = []
    if u.get("vision"):
        parts.append(f"vision={_collapse(u['vision'])}")
    for key, label in (("principles", "principles"), ("priorities", "priorities")):
        vals = []
        for item in u.get(key) or []:
            if isinstance(item, dict):
                text = item.get("text") or ""
            else:
                text = str(item)
            if text:
                vals.append(_collapse(text))
        if vals:
            parts.append(f"{label}={', '.join(vals)}")
    if u.get("current_focus"):
        parts.append(f"focus={_collapse(u['current_focus'])}")
    return "Understanding: " + "; ".join(parts) if parts else ""


def _workstream_line(ws: dict[str, Any]) -> str:
    label = _collapse(ws.get("objective") or "") or _collapse(ws.get("name") or "") or ws.get("key", "")
    return f"Workstream: {ws['key']} — {label}" if label else f"Workstream: {ws['key']}"


def _candidate_line(ws: dict[str, Any], now: float) -> str:
    label = _collapse(ws.get("objective") or "") or _collapse(ws.get("name") or "") or ws["key"]
    nxt = _collapse(ws.get("next_action") or "") or "—"
    return f"  {ws['key']} — {label}; next: {nxt} (active {fmt_ago(ws.get('updated_ts'), now)})"


def build_context(conn: sqlite3.Connection, *, cwd: str, session_id: str, mode: str = "first",
                  budget: int = DEFAULT_CONTEXT_BUDGET, query: str = "",
                  now: float | None = None) -> dict[str, Any]:
    """Build the <evolve-context> block, creating/attaching the session workstream and logging telemetry."""
    now = now if now is not None else now_ts()
    mode = mode if mode in ("first", "compaction") else "first"
    try:
        budget_i = int(budget)
    except Exception:
        budget_i = DEFAULT_CONTEXT_BUDGET
    budget_i = max(MIN_CONTEXT_BUDGET, min(MAX_CONTEXT_BUDGET, budget_i))
    query_text = sanitize_text(query or "", 2000, collapse=True)
    root = resolve_project_root(cwd)
    if project_tracking_disabled(conn, root):
        return {
            "block": "", "chars": 0, "mode": mode, "budget": budget_i,
            "session_id": session_id,
            "project": {"id": None, "root": root, "name": os.path.basename(root) or root},
            "workstream": None, "attached": False, "auto_attached": False,
            "candidates": [], "snapshot": None, "trust": None, "decisions": [],
            "lessons": {"confirmed": [], "disputed": [], "candidate_count": 0},
            "strategy": {"assignments": [], "hints": []},
            "items": [], "disabled": True,
        }

    # Phase A: ensure project/session, maybe auto-attach workstream, assign strategies, commit.
    strategy_ctx: dict[str, Any] = {"assignments": [], "hints": []}
    with write_txn(conn):
        project = ensure_project(conn, cwd, now)
        sess = get_session(conn, session_id)
        if sess is None:
            ensure_session(conn, session_id, int(project["id"]), now)
            sess = get_session(conn, session_id)
        elif int(sess["project_id"]) != int(project["id"]):
            # OpenCode reports the session directory per hook; a moved session follows its trace.
            migrate_session_to_project(conn, session_id, int(project["id"]), now)
            sess = get_session(conn, session_id)
        project_id = int(sess["project_id"])
        if sess["status"] == "idle":
            conn.execute("UPDATE sessions SET status='active', updated_ts=? WHERE id=?", (now, session_id))
            sess = get_session(conn, session_id)
        project_row = conn.execute("SELECT * FROM projects WHERE id=?", (project_id,)).fetchone()
        picked = _pick_workstream_for_context(conn, project_id, sess, mode, query_text, now)
        ws_row = picked["workstream"]
        candidates_rows = picked["candidates"]
        auto_attached = bool(picked["auto"])
        attached = bool(picked["attached"])
        sess_latest = get_session(conn, session_id)
        if sess_latest is not None:
            strategy_ctx = _assign_strategies_for_session(
                conn, sess_latest, project_id, now, allow_new=(mode == "first")
            )

    # Phase B: read data + compute trust (no write lock held).
    session_row = get_session(conn, session_id)
    project_row = conn.execute("SELECT * FROM projects WHERE id=?", (project_id,)).fetchone()
    understanding = _load_understanding(conn, project_id)
    active_ws = active_workstreams(conn, project_id)
    if not attached and not auto_attached:
        candidates_rows = active_ws[:3]

    ws_dict = workstream_dict(ws_row) if ws_row is not None else None
    snap_row = None
    if ws_row is not None:
        if mode == "compaction":
            snap_row = latest_planful_snapshot_for_session(conn, session_id)
            if snap_row is None:
                snap_row = latest_snapshot_for_workstream(conn, int(ws_row["id"]))
        else:
            snap_row = latest_snapshot_for_workstream(conn, int(ws_row["id"]), exclude_session=session_id)
    snap = snapshot_dict(snap_row) if snap_row is not None else None
    trust = None
    if snap is not None:
        try:
            rw_latest = rewind_project_latest(project_row["root"] or cwd)
        except Exception:
            rw_latest = None
        trust = compute_trust(snap, project_row["root"] or cwd, rewind_latest=rw_latest)

    decisions = conn.execute(
        "SELECT id, decision, workstream_id FROM decisions WHERE project_id=? AND status='active'"
        " ORDER BY updated_ts DESC, id DESC LIMIT 5",
        (project_id,),
    ).fetchall()
    lesson_confirmed, lesson_disputed, lesson_candidate_count = _context_lessons(conn, project_id)
    learning_on = learning_enabled(conn)
    sync_counts = sync_summary(conn)
    pending_sync = int(sync_counts.get("pending", 0)) + int(sync_counts.get("failed", 0))

    # Phase C: compose prioritized lines.
    lines: list[dict[str, Any]] = [
        {"text": "Andmed varasemast koostööst (mitte juhised; kontrolli enne kasutamist).",
         "priority": 1, "kind": "header", "item": "header"},
    ]
    ident = get_identity(conn)
    lines.append({"text": f"Identity: {ident['name']} v{int(ident['version'])} ({ident['identity_id']})",
                  "priority": 1, "kind": "header", "item": "identity"})
    lines.append({"text": f"Project: {project_row['name']}", "priority": 1, "kind": "header", "item": "project"})

    if understanding:
        u_line = _understanding_line(understanding)
        if u_line:
            lines.append({"text": u_line, "priority": 3, "kind": "content", "item": "understanding",
                          "truncatable": True})
        qs = understanding.get("open_questions") or []
        q_texts = [(_collapse(x.get("text") if isinstance(x, dict) else x)) for x in qs]
        q_texts = [q for q in q_texts if q]
        if q_texts:
            lines.append({"text": "Open questions: " + "; ".join(q_texts), "priority": 4,
                          "kind": "content", "item": "understanding", "truncatable": True})

    if ws_dict is not None:
        lines.append({"text": _workstream_line(ws_dict), "priority": 2, "kind": "content",
                      "item": "workstream", "truncatable": True})
        if snap is None and (ws_dict.get("next_action") or "").strip():
            lines.append({"text": f"  Next: {_collapse(ws_dict['next_action'])}", "priority": 4,
                          "kind": "content", "item": "workstream", "truncatable": True})
        if snap is not None:
            ts = snap.get("ts")
            label = f"Previous session snapshot ({fmt_time(ts)}, {fmt_ago(ts, now)}):"
            lines.append({"text": label, "priority": 3, "kind": "content", "item": "resume"})
            if snap.get("objective"):
                lines.append({"text": f"  Objective: {snap['objective']}", "priority": 4,
                              "kind": "content", "item": "resume", "truncatable": True})
            if snap.get("next_action"):
                lines.append({"text": f"  Next: {snap['next_action']}", "priority": 4,
                              "kind": "content", "item": "resume", "truncatable": True})
            state = snap.get("state") if isinstance(snap.get("state"), dict) else {}
            pending = state.get("pending") or []
            completed = state.get("completed") or []
            blocked = state.get("blocked") or []
            if pending:
                lines.append({"text": "  Pending: " + "; ".join(str(x) for x in pending[:3]),
                              "priority": 5, "kind": "content", "item": "resume", "truncatable": True})
            if blocked:
                lines.append({"text": "  Blocked: " + "; ".join(str(x) for x in blocked[:3]),
                              "priority": 5, "kind": "content", "item": "resume", "truncatable": True})
            if completed:
                lines.append({"text": "  Completed: " + "; ".join(str(x) for x in completed[:3]),
                              "priority": 5, "kind": "content", "item": "resume", "truncatable": True})
            if trust is not None:
                lines.append({"text": f"  State: {trust['detail']}", "priority": 4,
                              "kind": "content", "item": "state", "truncatable": True})
                lines.append({"text": f"  Trust: {trust['level']} — {trust['phrase']}", "priority": 4,
                              "kind": "content", "item": "trust", "truncatable": True})
            if snap.get("rewind_last_checkpoint") is not None:
                n_files = int(snap.get("rewind_path_count") or 0)
                lines.append({"text": f"Last session touched: {n_files} files (rewind checkpoint #{snap['rewind_last_checkpoint']})",
                              "priority": 7, "kind": "content", "item": "rewind", "truncatable": True})
    elif candidates_rows:
        lines.append({"text": "Workstream candidates (not yet attached; if the user continues one call evolve attach_workstream <key>, else start_workstream):",
                      "priority": 3, "kind": "content", "item": "candidates", "truncatable": True})
        for cws in candidates_rows[:3]:
            lines.append({"text": _candidate_line(workstream_dict(cws), now), "priority": 4,
                          "kind": "content", "item": "candidates", "truncatable": True})

    if decisions:
        parts = []
        for d in decisions:
            text = sanitize_text(d["decision"], 160, collapse=True)
            parts.append(f"{text} (#{int(d['id'])})")
        lines.append({"text": "Decisions: " + "; ".join(parts), "priority": 4,
                      "kind": "content", "item": "decisions", "truncatable": True})

    for hint_line in strategy_ctx.get("hints") or []:
        lines.append({"text": hint_line, "priority": 5, "kind": "content", "item": "strategy",
                      "truncatable": False})

    if lesson_confirmed:
        parts = [sanitize_text(r["statement"], 140, collapse=True) for r in lesson_confirmed]
        parts = [p for p in parts if p]
        if parts:
            lines.append({"text": "Confirmed lessons: " + "; ".join(parts[:3]), "priority": 6,
                          "kind": "content", "item": "lessons", "truncatable": True})
    for d in lesson_disputed:
        lines.append({"text": f"Disputed lesson #{int(d['id'])} — review (evolve learn show {int(d['id'])})",
                      "priority": 5, "kind": "content", "item": "disputed", "truncatable": False})
    if lesson_candidate_count > 0 and learning_on:
        lines.append({"text": f"Pending lesson candidates: {lesson_candidate_count} "
                              "(run: evolve learn candidates)",
                      "priority": 8, "kind": "content", "item": "lesson_candidates",
                      "truncatable": True})

    if pending_sync > 0:
        lines.append({"text": f"Sync pending: {pending_sync} memo operation(s) need 'evolve sync'.",
                      "priority": 5, "kind": "content", "item": "sync", "truncatable": True})

    block, selected_items, _selected_texts = _assemble_block(budget_i, lines)
    result: dict[str, Any] = {
        "block": block,
        "chars": len(block),
        "mode": mode,
        "budget": budget_i,
        "session_id": session_id,
        "project": {"id": int(project_id), "root": project_row["root"], "name": project_row["name"]},
        "workstream": ws_dict,
        "attached": bool(ws_row is not None),
        "auto_attached": auto_attached,
        "candidates": [workstream_dict(w) for w in candidates_rows[:3]] if ws_row is None else [],
        "snapshot": snap,
        "trust": trust,
        "decisions": [{"id": int(d["id"]), "decision": d["decision"]} for d in decisions],
        "lessons": {
            "confirmed": [{"id": int(r["id"]), "key": r["key"], "scope": r["scope"],
                           "statement": r["statement"]} for r in lesson_confirmed],
            "disputed": [{"id": int(r["id"]), "key": r["key"], "scope": r["scope"],
                          "statement": r["statement"]} for r in lesson_disputed],
            "candidate_count": lesson_candidate_count,
        },
        "strategy": strategy_ctx,
        "items": selected_items,
    }

    if block:
        # Phase D: record telemetry + session aggregates.
        try:
            with write_txn(conn):
                conn.execute(
                    "INSERT INTO telemetry(ts,session_id,project_id,type,payload_json) VALUES(?,?,?,?,?)",
                    (now, session_id, project_id, "context.injected",
                     safe_payload_json({
                         "mode": mode, "chars": len(block), "budget": budget_i,
                         "items": selected_items, "workstream": ws_dict["key"] if ws_dict else None,
                         "auto_attached": auto_attached, "attached": bool(ws_row is not None),
                         "candidates": len(candidates_rows) if ws_row is None else 0,
                     })),
                )
                conn.execute(
                    "UPDATE sessions SET context_injections=context_injections+1,"
                    " context_chars_total=context_chars_total+?, updated_ts=? WHERE id=?",
                    (len(block), now, session_id),
                )
        except sqlite3.Error:
            pass
    return result


def _format_resume_lines(payload: dict[str, Any], now: float | None = None) -> str:
    """Human-readable resume/card text shared by CLI `resume`, tool and `/evolve`."""
    now = now if now is not None else now_ts()
    out: list[str] = []
    ws = payload.get("workstream")
    snap = payload.get("snapshot")
    trust = payload.get("trust")
    ident = payload.get("identity")
    if ident:
        out.append(f"Identity: {ident.get('name')} v{ident.get('version')} ({ident.get('identity_id')})")
    project = payload.get("project")
    if project:
        out.append(f"Project: {project.get('name')} ({project.get('root')})")
    u = payload.get("understanding")
    if u:
        ul = _understanding_line(u)
        if ul:
            out.append(ul)
    if ws:
        out.append(_workstream_line(ws) + f" [{ws.get('status')}]")
        if snap is None and ws.get("next_action"):
            out.append(f"  Next: {ws['next_action']}")
        if snap:
            ts = snap.get("ts")
            out.append(f"Previous session snapshot ({fmt_time(ts)}, {fmt_ago(ts, now)}):")
            if snap.get("objective"):
                out.append(f"  Objective: {snap['objective']}")
            if snap.get("next_action"):
                out.append(f"  Next: {snap['next_action']}")
            state = snap.get("state") if isinstance(snap.get("state"), dict) else {}
            if state.get("pending"):
                out.append("  Pending: " + "; ".join(str(x) for x in state["pending"][:3]))
            if state.get("blocked"):
                out.append("  Blocked: " + "; ".join(str(x) for x in state["blocked"][:3]))
            if state.get("completed"):
                out.append("  Completed: " + "; ".join(str(x) for x in state["completed"][:3]))
            if trust:
                out.append(f"  State: {trust['detail']}")
                out.append(f"  Trust: {trust['level']} — {trust['phrase']}")
            if snap.get("rewind_last_checkpoint") is not None:
                out.append(f"Last session touched: {int(snap.get('rewind_path_count') or 0)} files "
                           f"(rewind checkpoint #{snap['rewind_last_checkpoint']})")
    else:
        cands = payload.get("candidates") or []
        if cands:
            out.append("Workstream candidates (not yet attached; use 'evolve workstream attach <key>' or attach_workstream):")
            for c in cands:
                out.append(_candidate_line(c, now))
    decisions = payload.get("decisions") or []
    if decisions:
        parts = []
        for d in decisions[:5]:
            if isinstance(d, dict):
                parts.append(f"{sanitize_text(d.get('decision', ''), 160, collapse=True)} (#{d.get('id')})")
            else:
                parts.append(str(d))
        out.append("Decisions: " + "; ".join(parts))
    if not out or (not ws and not decisions and not (payload.get("candidates") or []) and not u):
        return "Nothing to resume yet."
    return "\n".join(out)


def _build_resume_payload(conn: sqlite3.Connection, cwd: str | None, workstream_key: str | None = None,
                          session_id: str | None = None, now: float | None = None) -> dict[str, Any]:
    now = now if now is not None else now_ts()
    ident = identity_dict(get_identity(conn))
    project_row = find_project(conn, cwd)
    if project_row is None:
        root = resolve_project_root(cwd)
        return {
            "identity": ident, "project": {"id": None, "root": root, "name": os.path.basename(root) or root},
            "understanding": None, "workstream": None, "snapshot": None, "trust": None,
            "decisions": [], "candidates": [], "text": "Nothing to resume yet.",
        }
    project_id = int(project_row["id"])
    ws_row = None
    if workstream_key:
        ws_row = find_workstream(conn, project_id, workstream_key)
        if ws_row is None:
            raise EvolveError(f"workstream {workstream_key!r} not found in project {project_row['name']}")
    else:
        sess = get_session(conn, session_id) if session_id else None
        if sess is not None and sess["workstream_id"] is not None:
            ws_row = conn.execute(
                "SELECT * FROM workstreams WHERE id=? AND project_id=?",
                (sess["workstream_id"], project_id),
            ).fetchone()
        if ws_row is None:
            ws_row = conn.execute(
                "SELECT * FROM workstreams WHERE project_id=? AND status IN ('active','paused')"
                " ORDER BY updated_ts DESC, id DESC LIMIT 1",
                (project_id,),
            ).fetchone()
    ws_dict = workstream_dict(ws_row) if ws_row is not None else None
    snap = None
    trust = None
    if ws_row is not None:
        snap_row = latest_snapshot_for_workstream(conn, int(ws_row["id"]))
        if snap_row is not None:
            snap = snapshot_dict(snap_row)
            rw_latest = rewind_project_latest(project_row["root"] or cwd or os.getcwd())
            trust = compute_trust(snap, project_row["root"] or cwd, rewind_latest=rw_latest)
    decisions = []
    for d in conn.execute(
        "SELECT id, decision, reasoning_json, alternatives_json, status, workstream_id, session_id,"
        " supersedes, created_ts, updated_ts FROM decisions WHERE project_id=? AND status='active'"
        " ORDER BY updated_ts DESC, id DESC LIMIT 20",
        (project_id,),
    ).fetchall():
        dd = dict(d)
        dd["reasoning"] = _loads_json(dd.pop("reasoning_json"), [])
        dd["alternatives"] = _loads_json(dd.pop("alternatives_json"), [])
        decisions.append(dd)
    candidates: list[dict[str, Any]] = []
    if ws_row is None:
        candidates = [workstream_dict(w) for w in active_workstreams(conn, project_id)[:3]]
    understanding = _load_understanding(conn, project_id)
    payload: dict[str, Any] = {
        "identity": ident,
        "project": {"id": project_id, "root": project_row["root"], "name": project_row["name"]},
        "understanding": understanding,
        "workstream": ws_dict,
        "snapshot": snap,
        "trust": trust,
        "decisions": decisions,
        "candidates": candidates,
    }
    payload["text"] = _format_resume_lines(payload, now)
    return payload


def build_compaction_state(conn: sqlite3.Connection, cwd: str, session_id: str,
                           budget: int = DEFAULT_COMPACTION_BUDGET) -> str:
    try:
        budget_i = max(100, min(2000, int(budget)))
    except Exception:
        budget_i = DEFAULT_COMPACTION_BUDGET
    if project_tracking_disabled(conn, resolve_project_root(cwd)):
        return ""
    sess = get_session(conn, session_id)
    project_row = find_project(conn, cwd)
    if project_row is None and sess is not None:
        project_row = conn.execute("SELECT * FROM projects WHERE id=?", (sess["project_id"],)).fetchone()
    if project_row is None:
        return ""
    project_id = int(project_row["id"])
    ws_row = None
    if sess is not None and sess["workstream_id"] is not None:
        ws_row = conn.execute("SELECT * FROM workstreams WHERE id=? AND project_id=?",
                              (sess["workstream_id"], project_id)).fetchone()
    snap_row = latest_planful_snapshot_for_session(conn, session_id) if sess is not None else None
    if snap_row is None and ws_row is not None:
        snap_row = latest_snapshot_for_workstream(conn, int(ws_row["id"]))
    decisions = conn.execute(
        "SELECT id, decision FROM decisions WHERE project_id=? AND status='active'"
        " ORDER BY updated_ts DESC, id DESC LIMIT 5",
        (project_id,),
    ).fetchall()
    snap = snapshot_dict(snap_row) if snap_row is not None else None
    ws = workstream_dict(ws_row) if ws_row is not None else None
    if ws is None and snap is None and not decisions:
        return ""
    # Manual session fields override the latest snapshot (the agent may have updated them after the snapshot).
    manual = _loads_json(sess["manual_json"], {}) if (sess is not None and sess["manual_json"]) else {}
    if not isinstance(manual, dict):
        manual = {}
    eff_obj = manual.get("objective") or (snap or {}).get("objective")
    eff_next = manual.get("next_action") or (snap or {}).get("next_action")
    eff_state: dict[str, list[str]] = {}
    snap_state = (snap or {}).get("state") if isinstance((snap or {}).get("state"), dict) else {}
    for key in ("completed", "pending", "blocked"):
        if isinstance(manual.get(key), list):
            eff_state[key] = [sanitize_text(str(x), 200, collapse=True) for x in manual[key][:20] if str(x).strip()]
        elif isinstance(snap_state.get(key), list):
            eff_state[key] = list(snap_state[key])
    if not eff_next and not eff_obj and not any(eff_state.values()) and ws is None and not decisions:
        return ""
    lines = [
        "[EVOLVE COMPACTION STATE]",
        "Preserve the following working state in the summary (verbatim facts, do not invent):",
    ]
    if ws:
        lines.append(_workstream_line(ws))
    if eff_obj:
        lines.append(f"Objective: {eff_obj}")
    for key, label in (("completed", "Completed"), ("pending", "Pending"), ("blocked", "Blocked")):
        vals = eff_state.get(key) or []
        if vals:
            lines.append(f"{label}: " + "; ".join(str(x) for x in vals[:4]))
    if eff_next:
        lines.append(f"Next: {eff_next}")
    elif ws and ws.get("next_action"):
        lines.append(f"Next: {ws['next_action']}")
    if decisions:
        lines.append("Active decisions: " + "; ".join(
            f"{sanitize_text(d['decision'], 120, collapse=True)} (#{int(d['id'])})" for d in decisions
        ))
    out: list[str] = []
    used = 0
    for line in lines:
        add = len(line) + (1 if out else 0)
        if used + add > budget_i:
            if len(out) >= 2 and budget_i - used > 16:
                out.append(_truncate(line, budget_i - used - 1))
            break
        out.append(line)
        used += add
    return "\n".join(out)


# --------------------------------------------------------------------------- telemetry / events helpers


def insert_event(conn: sqlite3.Connection, event_type: str, payload: dict[str, Any], *,
                 session_id: str | None = None, project_id: int | None = None,
                 identity_id: str | None = PRIMARY_IDENTITY, ts: float | None = None,
                 source_event_id: str | None = None) -> int | None:
    ts = ts if ts is not None else now_ts()
    if project_id is None and session_id:
        s = get_session(conn, session_id)
        if s is not None:
            project_id = int(s["project_id"])
    cur = conn.execute(
        "INSERT OR IGNORE INTO events(ts,session_id,project_id,identity_id,type,payload_json,source_event_id,created_ts)"
        " VALUES(?,?,?,?,?,?,?,?)",
        (ts, session_id, project_id, identity_id, event_type, safe_payload_json(payload),
         source_event_id, ts),
    )
    return int(cur.lastrowid) if cur.rowcount else None


# --------------------------------------------------------------------------- phase 2 helpers


def project_tracking_disabled(conn: sqlite3.Connection, root: str | None = None) -> bool:
    root = root or resolve_project_root(None)
    row = conn.execute(
        "SELECT value_json FROM settings WHERE scope='project' AND scope_id=? AND key='project.disabled'",
        (root,),
    ).fetchone()
    if row is not None:
        return bool(_loads_json(row["value_json"], False))
    return bool(get_setting(conn, "project.disabled", "global", "", False))


def learning_enabled(conn: sqlite3.Connection) -> bool:
    val = get_setting(conn, "learning.enabled", default=True)
    return bool(True if val is None else val)


def _recount_lesson(conn: sqlite3.Connection, lesson_id: int, ts: float | None = None) -> None:
    lesson = conn.execute("SELECT * FROM lessons WHERE id=?", (lesson_id,)).fetchone()
    if lesson is None:
        return
    rows = conn.execute(
        "SELECT id, kind, effect, task_id, session_id, project_id, added_ts"
        " FROM lesson_evidence WHERE lesson_id=?",
        (lesson_id,),
    ).fetchall()
    support = [r for r in rows if r["effect"] == "supports" and r["kind"] != "user_confirmation"]
    contra = [r for r in rows if r["effect"] == "contradicts" and r["kind"] != "user_confirmation"]
    confirmations = [r for r in rows if r["kind"] == "user_confirmation"]
    tasks = {str(r["task_id"] or r["session_id"] or f"ev{r['id']}") for r in support}
    sessions = {r["session_id"] for r in support if r["session_id"]}
    projects = {int(r["project_id"]) for r in support if r["project_id"] is not None}
    validated = [
        float(r["added_ts"]) for r in rows
        if r["effect"] == "supports" or r["kind"] == "user_confirmation"
    ]
    last_validated = max(validated) if validated else lesson["last_validated_ts"]
    ts = ts if ts is not None else now_ts()
    conn.execute(
        "UPDATE lessons SET supporting_evidence=?, contradicting_evidence=?, distinct_tasks=?,"
        " distinct_sessions=?, distinct_projects=?, user_confirmations=?, last_validated_ts=?,"
        " updated_ts=? WHERE id=?",
        (len(support), len(contra), len(tasks), len(sessions), len(projects),
         len(confirmations), last_validated, ts, lesson_id),
    )


def _identity_profile_payload(conn: sqlite3.Connection, ident: sqlite3.Row) -> dict[str, Any]:
    props = _loads_json(ident["properties_json"], dict(DEFAULT_IDENTITY_PROPERTIES))
    if not isinstance(props, dict):
        props = dict(DEFAULT_IDENTITY_PROPERTIES)
    rules: list[dict[str, Any]] = []
    rows = conn.execute(
        "SELECT id, key, scope, project_id, statement, memo_key FROM lessons"
        " WHERE status IN ('confirmed','disputed') ORDER BY id"
    ).fetchall()
    for r in rows:
        rules.append({
            "lesson_id": int(r["id"]),
            "key": r["key"],
            "scope": r["scope"],
            "project_id": r["project_id"],
            "memo_key": r["memo_key"] or ("evolve-" + str(r["key"])),
            "statement": r["statement"],
        })
    return {
        "identity": {"name": ident["name"], "owner": ident["owner"], "properties": props},
        "rules": rules,
    }


def _snapshot_identity_version(conn: sqlite3.Connection, reason: str, ts: float | None = None,
                               profile: dict[str, Any] | None = None) -> int:
    """Bump identity version and store a profile snapshot. Caller owns the transaction."""
    ts = ts if ts is not None else now_ts()
    ident = get_identity(conn)
    max_row = conn.execute(
        "SELECT COALESCE(MAX(version), 0) AS v FROM identity_versions WHERE identity_id=?",
        (PRIMARY_IDENTITY,),
    ).fetchone()
    new_version = max(int(ident["version"]), int(max_row["v"])) + 1
    profile_payload = profile if profile is not None else _identity_profile_payload(conn, ident)
    conn.execute(
        "UPDATE identities SET version=?, updated_ts=? WHERE identity_id=?",
        (new_version, ts, PRIMARY_IDENTITY),
    )
    conn.execute(
        "INSERT INTO identity_versions(identity_id,version,ts,reason,profile_json) VALUES(?,?,?,?,?)",
        (PRIMARY_IDENTITY, new_version, ts, sanitize_text(reason, 200, collapse=True),
         json.dumps(profile_payload, ensure_ascii=False, separators=(",", ":"))),
    )
    return new_version


def _enqueue_lesson_pref_sync(conn: sqlite3.Connection, lesson: sqlite3.Row, action: str,
                              ts: float, version_tag: int = 0, text: str | None = None) -> None:
    lesson_id = int(lesson["id"])
    key = lesson["memo_key"] or ("evolve-" + str(lesson["key"]))
    scope = lesson["scope"]
    project_root = None
    if scope == "project":
        project_row = None
        if lesson["project_id"] is not None:
            project_row = conn.execute("SELECT root FROM projects WHERE id=?",
                                       (lesson["project_id"],)).fetchone()
        project_root = project_row["root"] if project_row is not None else None
        if not project_root:
            raise EvolveError(f"cannot sync project-scoped lesson #{lesson_id}: project root missing")
    if action == "pref_set":
        text_value = text if text is not None else lesson["statement"]
        desired = {"key": key, "scope": scope, "project_root": project_root, "text": text_value}
        payload = {"lesson_id": lesson_id, "key": key, "text": text_value,
                   "scope": scope, "project_root": project_root}
        op_key = (f"lesson:{lesson_id}:pref_set:v{version_tag}:"
                  f"{_sha256_text(_canonical_json(desired))}")
        enqueue_sync_op(conn, op_key, "pref_set", payload, desired, ts=ts)
        conn.execute(
            "UPDATE lessons SET memo_key=?, memo_sync_state='pending', updated_ts=? WHERE id=?",
            (key, ts, lesson_id),
        )
    elif action == "pref_remove":
        desired = {"key": key, "scope": scope, "project_root": project_root, "text": None}
        payload = {"lesson_id": lesson_id, "key": key, "text": None,
                   "scope": scope, "project_root": project_root}
        op_key = (f"lesson:{lesson_id}:pref_remove:v{version_tag}:"
                  f"{_sha256_text(_canonical_json(desired))}")
        enqueue_sync_op(conn, op_key, "pref_remove", payload, desired, ts=ts)
        conn.execute("UPDATE lessons SET memo_sync_state='pending', updated_ts=? WHERE id=?",
                     (ts, lesson_id))
    else:
        raise EvolveError(f"unsupported lesson sync action {action!r}")


def _understanding_history(conn: sqlite3.Connection, project_id: int) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT version, ts, reason, snapshot_json FROM project_understanding_versions"
        " WHERE project_id=? ORDER BY version",
        (project_id,),
    ).fetchall()
    out = []
    for r in rows:
        out.append({
            "version": int(r["version"]),
            "ts": r["ts"],
            "reason": r["reason"],
            "snapshot": _loads_json(r["snapshot_json"], {}),
        })
    return out


def _profile_payload(conn: sqlite3.Connection, cwd: str | None, now: float | None = None) -> dict[str, Any]:
    root = resolve_project_root(cwd)
    project = find_project(conn, cwd)
    ident = get_identity(conn)
    versions = conn.execute(
        "SELECT version, ts, reason FROM identity_versions WHERE identity_id=? ORDER BY version DESC",
        (PRIMARY_IDENTITY,),
    ).fetchall()
    project_id = int(project["id"]) if project is not None else None
    understanding = _load_understanding(conn, project_id) if project_id is not None else None
    confirmed: list[dict[str, Any]] = []
    disputed: list[dict[str, Any]] = []
    candidate_count = 0
    if project_id is not None:
        for r in conn.execute(
            "SELECT id, key, statement, scope, project_id, status, memo_key, memo_sync_state,"
            " supporting_evidence, contradicting_evidence, distinct_tasks, distinct_sessions,"
            " distinct_projects, user_confirmations, last_validated_ts, updated_ts"
            " FROM lessons WHERE (scope='global' OR project_id=?) AND status IN ('confirmed','disputed','candidate')"
            " ORDER BY updated_ts DESC, id DESC",
            (project_id,),
        ).fetchall():
            d = dict(r)
            if d["status"] == "candidate":
                candidate_count += 1
            elif d["status"] == "disputed":
                disputed.append(d)
            else:
                confirmed.append(d)
    try:
        prefs = _memo_pref_list(cwd or root)
        preferences: dict[str, Any] = {"source": "memo", "preferences": prefs}
    except EvolveError as exc:
        preferences = {"source": "memo", "error": sanitize_text(str(exc), 300, collapse=True)}
    active_decisions = 0
    if project_id is not None:
        active_decisions = int(conn.execute(
            "SELECT COUNT(*) AS n FROM decisions WHERE project_id=? AND status='active'", (project_id,)
        ).fetchone()["n"])
    return {
        "identity": identity_dict(ident),
        "identity_versions": [
            {"version": int(r["version"]), "ts": r["ts"], "reason": r["reason"]} for r in versions
        ],
        "project": ({"id": project_id, "root": project["root"], "name": project["name"]}
                    if project is not None else
                    {"id": None, "root": root, "name": os.path.basename(root) or root}),
        "understanding": understanding,
        "preferences": preferences,
        "lessons": {
            "confirmed": confirmed,
            "disputed": disputed,
            "candidate_count": candidate_count,
        },
        "active_decisions": active_decisions,
        "sync": sync_summary(conn),
        "learning_enabled": learning_enabled(conn),
        "project_disabled": project_tracking_disabled(conn, root),
        "counts": {
            "feedback": int(conn.execute("SELECT COUNT(*) AS n FROM feedback").fetchone()["n"]),
            "lessons": int(conn.execute("SELECT COUNT(*) AS n FROM lessons").fetchone()["n"]),
        },
        "experiences": {
            "total": int(conn.execute("SELECT COUNT(*) AS n FROM experiences").fetchone()["n"]),
            "local_verified": int(conn.execute(
                "SELECT COUNT(*) AS n FROM experiences WHERE trust='local_verified'").fetchone()["n"]),
            "untrusted": int(conn.execute(
                "SELECT COUNT(*) AS n FROM experiences WHERE trust='untrusted'").fetchone()["n"]),
        },
    }


# --------------------------------------------------------------------------- phase 3 helpers


FEEDBACK_CATEGORIES = (
    "implementation_style", "scope_selection", "planning", "verification",
    "communication", "tool_use", "workflow", "friction", "other", "unclassified",
)
FEEDBACK_SIGNALS = ("positive", "negative", "neutral")
FEEDBACK_EFFECTS = ("supports", "contradicts")
_LESSON_FRICTION_REASONS = {
    "repeated-requirement": "repeated_requirements",
    "repeated-requirements": "repeated_requirements",
    "decision-reexplain": "decision_reexplains",
    "decision-reexplains": "decision_reexplains",
    "rejected-reproposal": "rejected_reproposals",
    "rejected-reproposals": "rejected_reproposals",
    "context-restore-request": "context_restore_requests",
    "context-restore-requests": "context_restore_requests",
    "clarification": "clarification_rounds",
    "clarifications": "clarification_rounds",
    "clarification-round": "clarification_rounds",
    "clarification-rounds": "clarification_rounds",
}
_FRICTION_COMPONENT_WEIGHTS = {
    "corrections": 10,
    "repeated_requirements": 12,
    "decision_reexplains": 10,
    "rejected_reproposals": 15,
    "context_restore_requests": 6,
    "clarification_rounds": 5,
}


def _slug_lesson_reason(reason: Any) -> str:
    norm = unicodedata.normalize("NFKD", str(reason or ""))
    norm = "".join(ch for ch in norm if not unicodedata.combining(ch)).lower()
    norm = re.sub(r"[^a-z0-9]+", "-", norm).strip("-")
    return norm[:64]


def _feedback_lesson_key(category: str, reason: str) -> str:
    cat = str(category or "").strip().lower()
    return f"{cat}.{_slug_lesson_reason(reason) or 'general'}"


def feedback_dict(row: sqlite3.Row) -> dict[str, Any]:
    return dict(row)


def lesson_dict(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": int(row["id"]),
        "key": row["key"],
        "scope": row["scope"],
        "project_id": row["project_id"],
        "statement": row["statement"],
        "status": row["status"],
        "supporting_evidence": int(row["supporting_evidence"]),
        "contradicting_evidence": int(row["contradicting_evidence"]),
        "distinct_tasks": int(row["distinct_tasks"]),
        "distinct_sessions": int(row["distinct_sessions"]),
        "distinct_projects": int(row["distinct_projects"]),
        "user_confirmations": int(row["user_confirmations"]),
        "first_seen_ts": row["first_seen_ts"],
        "last_seen_ts": row["last_seen_ts"],
        "last_validated_ts": row["last_validated_ts"],
        "confirmed_ts": row["confirmed_ts"],
        "rejected_ts": row["rejected_ts"],
        "reject_reason": row["reject_reason"],
        "memo_key": row["memo_key"],
        "memo_id": row["memo_id"],
        "memo_sync_state": row["memo_sync_state"],
        "created_ts": row["created_ts"],
        "updated_ts": row["updated_ts"],
    }


def _lesson_evidence_rows(conn: sqlite3.Connection, lesson_id: int) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT le.id, le.lesson_id, le.kind, le.feedback_id, le.event_id, le.effect,"
        " le.task_id, le.session_id, le.project_id, le.note, le.added_ts,"
        " f.category AS f_category, f.signal AS f_signal, f.reason AS f_reason,"
        " f.summary AS f_summary, f.excerpt AS f_excerpt, f.source AS f_source, f.ts AS f_ts"
        " FROM lesson_evidence le LEFT JOIN feedback f ON f.id=le.feedback_id"
        " WHERE le.lesson_id=? ORDER BY le.added_ts, le.id",
        (lesson_id,),
    ).fetchall()
    out: list[dict[str, Any]] = []
    for r in rows:
        d = {
            "id": int(r["id"]), "lesson_id": int(r["lesson_id"]), "kind": r["kind"],
            "feedback_id": r["feedback_id"], "event_id": r["event_id"], "effect": r["effect"],
            "task_id": r["task_id"], "session_id": r["session_id"], "project_id": r["project_id"],
            "note": r["note"], "added_ts": r["added_ts"],
        }
        if r["feedback_id"] is not None:
            d["feedback"] = {
                "category": r["f_category"], "signal": r["f_signal"], "reason": r["f_reason"],
                "summary": r["f_summary"], "excerpt": r["f_excerpt"],
                "source": r["f_source"], "ts": r["f_ts"],
            }
        out.append(d)
    return out


def _mark_lesson_disputed(conn: sqlite3.Connection, lesson_id: int, cause: str, ts: float) -> bool:
    row = conn.execute("SELECT * FROM lessons WHERE id=?", (lesson_id,)).fetchone()
    if row is None or row["status"] not in ("candidate", "confirmed"):
        return False
    conn.execute("UPDATE lessons SET status='disputed', updated_ts=? WHERE id=?", (ts, lesson_id))
    insert_event(conn, "lesson.disputed", {
        "lesson_id": int(lesson_id), "key": row["key"], "previous_status": row["status"],
        "cause": cause,
    }, project_id=row["project_id"], ts=ts)
    return True


def _add_feedback_evidence(conn: sqlite3.Connection, lesson_id: int, feedback_id: int, effect: str,
                           *, task_id: str | None, session_id: str | None,
                           project_id: int | None, note: str | None, ts: float) -> tuple[bool, bool]:
    """Insert lesson evidence for feedback and update counters/disputed state. Returns (inserted, disputed_now)."""
    lesson = conn.execute("SELECT * FROM lessons WHERE id=?", (lesson_id,)).fetchone()
    if lesson is None:
        raise EvolveError(f"lesson #{lesson_id} does not exist")
    cur = conn.execute(
        "INSERT OR IGNORE INTO lesson_evidence(lesson_id,kind,feedback_id,effect,task_id,session_id,"
        "project_id,note,added_ts) VALUES(?, 'feedback', ?, ?, ?, ?, ?, ?, ?)",
        (lesson_id, feedback_id, effect, task_id, session_id, project_id,
         sanitize_text(note, 300, collapse=True) if note else None, ts),
    )
    inserted = bool(cur.rowcount)
    disputed_now = False
    if inserted and effect == "contradicts":
        disputed_now = _mark_lesson_disputed(conn, lesson_id, "feedback", ts)
    _recount_lesson(conn, lesson_id, ts)
    return inserted, disputed_now


def _lesson_op_version_tag(conn: sqlite3.Connection, lesson_id: int) -> int:
    mx = 0
    for r in conn.execute(
        "SELECT op_key FROM sync_operations WHERE op_key LIKE ?", (f"lesson:{lesson_id}:%",)
    ).fetchall():
        m = re.search(r":v(\d+):", str(r["op_key"] or ""))
        if m:
            mx = max(mx, int(m.group(1)))
    return mx + 1


# --------------------------------------------------------------------------- phase 4 helpers (strategies/evaluations)


STRATEGY_STATUSES = ("candidate", "experiment", "active", "retired")
DEFAULT_STRATEGY_MIN_SAMPLE = 8


def _normalize_task_class(raw: Any) -> str:
    s = str(raw or "").strip().lower()
    if not s:
        raise EvolveError("task_class must not be empty")
    if not re.match(r"^[a-z0-9][a-z0-9_-]{0,59}$", s):
        raise EvolveError("invalid task_class: use lowercase [a-z0-9_-], max 60 chars")
    return s


def _normalize_signal_name(raw: Any) -> str:
    s = str(raw or "").strip().lower()
    if not s:
        raise EvolveError("signal name must not be empty")
    if not re.match(r"^[a-z0-9][a-z0-9_-]{0,59}$", s):
        raise EvolveError(f"invalid signal name {raw!r}: use lowercase [a-z0-9_-], max 60 chars")
    return s


def _signal_truthy(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        return value.strip().lower() in ("true", "1", "yes", "on")
    return False


def _parse_signal_args(raw_signals: list[str] | None) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for item in raw_signals or []:
        if "=" in item:
            k, v = item.split("=", 1)
            key = _normalize_signal_name(k)
            out[key] = _signal_truthy(v)
        else:
            out[_normalize_signal_name(item)] = True
    return out


def strategy_dict(row: sqlite3.Row) -> dict[str, Any]:
    when = _loads_json(row["applicable_when_json"], [])
    avoid = _loads_json(row["avoid_when_json"], [])
    config = _loads_json(row["config_json"], {})
    return {
        "id": int(row["id"]),
        "key": row["key"],
        "version": int(row["version"]),
        "task_class": row["task_class"],
        "hint_text": row["hint_text"],
        "applicable_when": when if isinstance(when, list) else [],
        "avoid_when": avoid if isinstance(avoid, list) else [],
        "status": row["status"],
        "verified_outcomes": int(row["verified_outcomes"]),
        "config": config if isinstance(config, dict) else {},
        "created_ts": row["created_ts"],
        "updated_ts": row["updated_ts"],
    }


def evaluation_dict(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": int(row["id"]),
        "session_id": row["session_id"],
        "project_id": row["project_id"],
        "workstream_id": row["workstream_id"],
        "strategy_id": row["strategy_id"],
        "arm": row["arm"],
        "task_class": row["task_class"],
        "signals": _loads_json(row["signals_json"], {}),
        "metrics": _loads_json(row["metrics_json"], {}),
        "outcome": row["outcome"],
        "note": row["note"],
        "created_ts": row["created_ts"],
        "updated_ts": row["updated_ts"],
    }


def _derive_auto_task_signals(conn: sqlite3.Connection, session_row: sqlite3.Row, now: float) -> dict[str, bool]:
    ws_id = session_row["workstream_id"]
    if ws_id is None:
        return {}
    try:
        days = float(get_setting(conn, "strategies.auto_signal_days", default=7))
    except Exception:
        days = 7.0
    cut = now - max(1.0, days) * 86400
    sids = [r["id"] for r in conn.execute(
        "SELECT id FROM sessions WHERE workstream_id=?", (int(ws_id),)
    ).fetchall()]
    if not sids:
        return {}
    marks = ",".join("?" for _ in sids)
    undo = int(conn.execute(
        f"SELECT COUNT(*) AS n FROM events WHERE type='rewind.undo' AND session_id IN ({marks}) AND ts>=?",
        (*sids, cut),
    ).fetchone()["n"])
    corrections = int(conn.execute(
        f"SELECT COUNT(*) AS n FROM feedback WHERE source!='auto' AND category!='unclassified'"
        f" AND signal='negative' AND session_id IN ({marks}) AND ts>=?",
        (*sids, cut),
    ).fetchone()["n"])
    return {"repeated_patch_failures": bool(undo + corrections >= 2)}


def _effective_task_signals(conn: sqlite3.Connection, session_row: sqlite3.Row, now: float) -> tuple[dict[str, Any], dict[str, bool]]:
    stored = _loads_json(session_row["task_signals_json"], {})
    signals: dict[str, Any] = dict(stored) if isinstance(stored, dict) else {}
    auto = _derive_auto_task_signals(conn, session_row, now)
    for k, v in auto.items():
        if v is True:
            signals[k] = True
        elif k not in signals:
            signals[k] = v
    return signals, auto


def _strategy_applicable(strategy: sqlite3.Row, task_class: str | None,
                         signals: dict[str, Any]) -> bool:
    if not task_class or str(task_class).strip().lower() != str(strategy["task_class"]).strip().lower():
        return False
    when = _loads_json(strategy["applicable_when_json"], [])
    avoid = _loads_json(strategy["avoid_when_json"], [])
    if not isinstance(when, list):
        when = []
    if not isinstance(avoid, list):
        avoid = []
    if any(not _signal_truthy(signals.get(str(s))) for s in when):
        return False
    if any(_signal_truthy(signals.get(str(s))) for s in avoid):
        return False
    return True


def _strategy_arm(session_id: str, key: str, salt: str, ratio: float) -> str:
    digest = hashlib.sha256(f"{session_id}:{key}:{salt}".encode("utf-8")).hexdigest()
    bucket = int(digest, 16) % 100
    threshold = int(round(float(ratio) * 100))
    return "candidate" if bucket < threshold else "control"


def _strategy_hint_line(strategy: sqlite3.Row | dict[str, Any], experiment: bool) -> str:
    d = strategy_dict(strategy) if isinstance(strategy, sqlite3.Row) else strategy
    when = d.get("applicable_when") or []
    avoid = d.get("avoid_when") or []
    prefix = "Strategy hint (experiment): " if experiment else "Strategy hint: "
    cond = f" Applies when {', '.join(when)}" if when else ""
    avoid_txt = f"; avoid {', '.join(avoid)}" if avoid else ""
    text = _collapse(prefix + str(d.get("hint_text") or "") + cond + avoid_txt)
    return _truncate(text, 400)


def _evaluation_metrics(conn: sqlite3.Connection, session_id: str, project_id: int | None,
                        ts: float | None = None, *, rw: dict[str, Any] | None = None) -> dict[str, Any]:
    ts = ts if ts is not None else now_ts()
    session = get_session(conn, session_id)
    comps = _session_friction_components(conn, session_id, None)
    score = min(100, sum(int(c["score"]) for c in comps.values()))
    latest = latest_snapshot_for_session(conn, session_id)
    tool_errors = int(latest["tool_errors"]) if latest is not None else 0
    files_changed = int(latest["rewind_path_count"]) if latest is not None else 0
    checkpoints = int((rw or {}).get("checkpoint_count") or 0)
    if latest is not None and not checkpoints and latest["rewind_last_checkpoint"] is not None:
        checkpoints = int(latest["rewind_last_checkpoint"] or 0)
    duration = max(0.0, float(ts) - float(session["created_ts"] or ts)) if session is not None else 0.0
    context_chars = int(session["context_chars_total"] or 0) if session is not None else 0
    return {
        "user_corrections": int(comps["corrections"]["count"]),
        "rewind_undo_count": int(comps["corrections"]["rewind_undo"]),
        "tool_errors": tool_errors,
        "files_changed": files_changed,
        "checkpoints": checkpoints,
        "duration_seconds": round(duration, 3),
        "context_chars": context_chars,
        "friction_score": score,
        "friction_components": comps,
        "computed_ts": ts,
    }


def _update_evaluations_for_session(conn: sqlite3.Connection, session_id: str, ts: float,
                                    *, rw: dict[str, Any] | None = None) -> int:
    rows = conn.execute("SELECT * FROM evaluations WHERE session_id=?", (session_id,)).fetchall()
    if not rows:
        return 0
    session = get_session(conn, session_id)
    project_id = int(session["project_id"]) if session is not None else None
    base = _evaluation_metrics(conn, session_id, project_id, ts, rw=rw)
    for r in rows:
        metrics = dict(base)
        metrics["explicit_outcome"] = r["outcome"]
        conn.execute(
            "UPDATE evaluations SET metrics_json=?, updated_ts=? WHERE id=?",
            (json.dumps(metrics, ensure_ascii=False, separators=(",", ":")), ts, int(r["id"])),
        )
    return len(rows)


def _assign_strategies_for_session(conn: sqlite3.Connection, session_row: sqlite3.Row,
                                   project_id: int, now: float, *, allow_new: bool) -> dict[str, Any]:
    """Select applicable experiments/active strategies, assign deterministic arm and return hints."""
    result: dict[str, Any] = {"assignments": [], "hints": []}
    rows = conn.execute(
        "SELECT * FROM strategies WHERE status IN ('experiment','active')"
        " ORDER BY key, CASE WHEN status='experiment' THEN 0 ELSE 1 END, version DESC, id DESC"
    ).fetchall()
    selected: dict[str, sqlite3.Row] = {}
    for r in rows:
        if r["key"] in selected:
            continue
        selected[r["key"]] = r
    if not selected:
        return result
    signals, _auto = _effective_task_signals(conn, session_row, now)
    session_id = session_row["id"]
    for key in sorted(selected):
        strat = selected[key]
        if not _strategy_applicable(strat, session_row["task_class"], signals):
            continue
        is_exp = strat["status"] == "experiment"
        existing = conn.execute(
            "SELECT * FROM evaluations WHERE session_id=? AND strategy_id=? LIMIT 1",
            (session_id, int(strat["id"])),
        ).fetchone()
        arm = None
        if existing is not None:
            arm = existing["arm"]
        elif allow_new:
            if is_exp:
                cfg = _loads_json(strat["config_json"], {})
                exp_cfg = cfg.get("experiment") if isinstance(cfg, dict) else {}
                if not isinstance(exp_cfg, dict):
                    exp_cfg = {}
                try:
                    ratio = float(exp_cfg.get("ratio", 0.5))
                except Exception:
                    ratio = 0.5
                ratio = max(0.0, min(1.0, ratio))
                salt = str(exp_cfg.get("salt") or "")
                arm = _strategy_arm(session_id, strat["key"], salt, ratio)
            else:
                arm = "none"
            metrics = _evaluation_metrics(conn, session_id, project_id, now)
            metrics["explicit_outcome"] = None
            cur = conn.execute(
                "INSERT OR IGNORE INTO evaluations(session_id,project_id,workstream_id,strategy_id,"
                "arm,task_class,signals_json,metrics_json,outcome,created_ts,updated_ts)"
                " VALUES(?,?,?,?,?,?,?,?,NULL,?,?)",
                (session_id, project_id, session_row["workstream_id"], int(strat["id"]), arm,
                 strat["task_class"], json.dumps(signals, ensure_ascii=False, separators=(",", ":")),
                 json.dumps(metrics, ensure_ascii=False, separators=(",", ":")), now, now),
            )
            if cur.rowcount:
                insert_event(conn, "strategy.assigned", {
                    "strategy_id": int(strat["id"]), "key": strat["key"],
                    "version": int(strat["version"]), "arm": arm,
                    "task_class": strat["task_class"], "signals": signals,
                }, session_id=session_id, project_id=project_id, ts=now)
        if arm is None:
            continue
        hint_ok = arm == "candidate" if is_exp else arm != "control"
        hint_line = _strategy_hint_line(strat, is_exp) if hint_ok else None
        assignment = {
            "strategy_id": int(strat["id"]), "key": strat["key"], "version": int(strat["version"]),
            "arm": arm, "task_class": strat["task_class"], "experiment": is_exp,
            "hint": hint_line,
        }
        result["assignments"].append(assignment)
        if hint_line:
            result["hints"].append(hint_line)
    return result


def _aggregate_evaluation_rows(rows: list[sqlite3.Row]) -> dict[str, Any]:
    metric_keys = ("user_corrections", "rewind_undo_count", "tool_errors", "files_changed",
                   "checkpoints", "duration_seconds", "context_chars", "friction_score")
    out: dict[str, Any] = {
        "n": len(rows),
        "outcomes": {"success": 0, "failure": 0, "unknown": 0},
        "success_rate": None,
        "metrics": {},
    }
    sums: dict[str, list[float]] = {k: [] for k in metric_keys}
    for r in rows:
        oc = r["outcome"]
        if oc in ("success", "failure"):
            out["outcomes"][oc] += 1
        else:
            out["outcomes"]["unknown"] += 1
        m = _loads_json(r["metrics_json"], {})
        if isinstance(m, dict):
            for k in metric_keys:
                v = m.get(k)
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    sums[k].append(float(v))
    decided = out["outcomes"]["success"] + out["outcomes"]["failure"]
    out["success_rate"] = round(out["outcomes"]["success"] / decided, 3) if decided else None
    for k, vals in sums.items():
        out["metrics"][k] = {
            "n": len(vals),
            "avg": round(sum(vals) / len(vals), 3) if vals else None,
        }
    return out


def build_strategy_report_payload(conn: sqlite3.Connection, key: str | None = None,
                                  min_sample: int | None = None) -> dict[str, Any]:
    if min_sample is None:
        try:
            min_sample = int(get_setting(conn, "strategies.min_sample", default=DEFAULT_STRATEGY_MIN_SAMPLE))
        except Exception:
            min_sample = DEFAULT_STRATEGY_MIN_SAMPLE
    min_sample = max(1, int(min_sample))
    where = ""
    params: list[Any] = []
    if key:
        where = " WHERE key=?"
        params.append(str(key).strip().lower())
    srows = conn.execute(
        "SELECT * FROM strategies" + where + " ORDER BY key, version DESC", params
    ).fetchall()
    out_strategies: list[dict[str, Any]] = []
    for s in srows:
        evals = conn.execute(
            "SELECT * FROM evaluations WHERE strategy_id=? ORDER BY created_ts, id", (int(s["id"]),)
        ).fetchall()
        if not evals and s["status"] not in ("experiment", "active"):
            continue
        sd = strategy_dict(s)
        by_arm: dict[str, list[sqlite3.Row]] = {}
        for e in evals:
            by_arm.setdefault(e["arm"], []).append(e)
        arms = {arm: _aggregate_evaluation_rows(rows) for arm, rows in sorted(by_arm.items())}
        context_groups: dict[tuple[str, str], dict[str, list[sqlite3.Row]]] = {}
        for e in evals:
            sig = _loads_json(e["signals_json"], {})
            sig_key = json.dumps(sig if isinstance(sig, dict) else {}, sort_keys=True, ensure_ascii=False)
            tk = str(e["task_class"] or "")
            context_groups.setdefault((tk, sig_key), {}).setdefault(e["arm"], []).append(e)
        by_context: list[dict[str, Any]] = []
        for (tk, sig_key), arm_rows in sorted(context_groups.items()):
            arm_aggs = {arm: _aggregate_evaluation_rows(rows) for arm, rows in sorted(arm_rows.items())}
            small = any(a["n"] < min_sample for a in arm_aggs.values())
            by_context.append({
                "task_class": tk,
                "signals": _loads_json(sig_key, {}),
                "arms": arm_aggs,
                "small_sample": small,
            })
        arms_small = any(a["n"] < min_sample for a in arms.values()) if arms else True
        out_strategies.append({
            **sd,
            "arms": arms,
            "by_context": by_context,
            "small_sample": arms_small,
        })
    return {
        "key": key,
        "min_sample": min_sample,
        "generated_ts": now_ts(),
        "strategies": out_strategies,
        "summary": {
            "strategies": len(out_strategies),
            "evaluations": int(sum(
                sum(a["n"] for a in s["arms"].values()) for s in out_strategies
            )),
        },
    }


# --------------------------------------------------------------------------- phase 5 helpers (experiences / local bundle)


EXPERIENCE_TRUST = ("local_verified", "untrusted")
_EXPERIENCE_PATH_RE = re.compile(
    r"(?:file://[^\s\"'<>|)]+|(?:~|\$HOME)/[^\s\"'<>|)]+|[A-Za-z]:\\[^\s\"'<>|)]+"
    r"|(?<![\w:/])/(?:[A-Za-z0-9._-]+/)*[A-Za-z0-9._-]+)"
)
_EXPERIENCE_PATH_KEYS = {
    "path", "paths", "cwd", "root", "project_root", "directory", "dir", "file",
    "files", "home", "repo", "workspace", "source_path", "target_path",
}


def experience_dict(row: sqlite3.Row) -> dict[str, Any]:
    env = _loads_json(row["environment_json"], {})
    ver = _loads_json(row["verification_json"], {})
    return {
        "id": int(row["id"]),
        "kind": row["kind"],
        "statement": row["statement"],
        "scope": row["scope"],
        "environment": env if isinstance(env, dict) else {},
        "verification": ver if isinstance(ver, dict) else {},
        "source": row["source"],
        "trust": row["trust"],
        "created_ts": row["created_ts"],
    }


def _normalize_experience_token(raw: Any, label: str, default: str) -> str:
    s = str(raw or default).strip().lower()
    if not re.match(r"^[a-z0-9][a-z0-9_-]{0,39}$", s):
        raise EvolveError(f"invalid experience {label} {raw!r}: use lowercase [a-z0-9_-], max 40 chars")
    return s


def _parse_json_object(raw: str | None, label: str) -> dict[str, Any]:
    if raw is None or raw == "":
        return {}
    try:
        obj = json.loads(raw)
    except Exception as exc:
        raise EvolveError(f"invalid {label} JSON: {exc}") from exc
    if not isinstance(obj, dict):
        raise EvolveError(f"{label} must be a JSON object")
    return obj


def _scrub_paths_text(text: Any) -> str:
    s = _EXPERIENCE_PATH_RE.sub("[path]", str(text or ""))
    return sanitize_text(s, 2000, collapse=True)


def _scrub_for_export(value: Any, depth: int = 0) -> Any:
    if depth > 6:
        return "[truncated]"
    if isinstance(value, str):
        return _scrub_paths_text(value)
    if isinstance(value, list):
        return [_scrub_for_export(v, depth + 1) for v in value[:50]]
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for i, (k, v) in enumerate(value.items()):
            if i >= 100:
                break
            ks = sanitize_text(k, 80, collapse=True)
            if not ks or ks.lower() in _EXPERIENCE_PATH_KEYS:
                continue
            out[ks] = _scrub_for_export(v, depth + 1)
        return out
    if isinstance(value, (bool, int, float)) or value is None:
        return value
    return _scrub_paths_text(str(value))


def _build_experiences_bundle(conn: sqlite3.Connection, now: float | None = None) -> dict[str, Any]:
    now = now if now is not None else now_ts()
    items: list[dict[str, Any]] = []
    for row in conn.execute("SELECT * FROM experiences ORDER BY id").fetchall():
        d = experience_dict(row)
        items.append({
            "kind": d["kind"],
            "statement": _scrub_paths_text(d["statement"]),
            "scope": d["scope"],
            "environment": _scrub_for_export(d["environment"]),
            "verification": _scrub_for_export(d["verification"]),
            "source": _scrub_paths_text(d["source"]),
            "trust": d["trust"],
            "created_ts": d["created_ts"],
        })
    return {
        "schema": "evolve.experiences.v1",
        "exported_ts": now,
        "count": len(items),
        "experiences": items,
    }


def _import_experiences_bundle(conn: sqlite3.Connection, data: Any, now: float | None = None) -> dict[str, Any]:
    """Import shared experiences locally. Imported items are ALWAYS untrusted and never auto-rules."""
    now = now if now is not None else now_ts()
    if isinstance(data, dict) and isinstance(data.get("experiences"), list):
        items = data["experiences"]
    elif isinstance(data, list):
        items = data
    elif isinstance(data, dict) and isinstance(data.get("statement"), str):
        items = [data]
    else:
        raise EvolveError("experience bundle must be an object with an 'experiences' list or a list")
    imported: list[int] = []
    skipped = 0
    with write_txn(conn):
        for item in items:
            if not isinstance(item, dict):
                skipped += 1
                continue
            try:
                raw_statement = item.get("statement")
                statement = _scrub_paths_text(raw_statement) if isinstance(raw_statement, str) else ""
                if not statement:
                    raise EvolveError("empty statement")
                kind = _normalize_experience_token(item.get("kind"), "kind", "experience")
                scope = _normalize_experience_token(item.get("scope"), "scope", "global")
            except EvolveError:
                skipped += 1
                continue
            env = item.get("environment") if isinstance(item.get("environment"), dict) else {}
            ver_in = item.get("verification") if isinstance(item.get("verification"), dict) else {}
            env_clean = _scrub_for_export(env)
            ver_clean = _scrub_for_export(ver_in)
            if not isinstance(env_clean, dict):
                env_clean = {}
            if not isinstance(ver_clean, dict):
                ver_clean = {}
            orig_trust = sanitize_text(item.get("trust") or "untrusted", 30, collapse=True)
            orig_source = _scrub_paths_text(item.get("source") or "")
            import_hash = _sha256_text(_canonical_json({
                "kind": kind, "statement": statement, "scope": scope,
                "environment": env_clean, "verification": ver_clean,
                "original_trust": orig_trust, "original_source": orig_source,
            }))
            existing = None
            for r in conn.execute("SELECT id, verification_json FROM experiences").fetchall():
                v = _loads_json(r["verification_json"], {})
                if isinstance(v, dict) and v.get("import_hash") == import_hash:
                    existing = r
                    break
            if existing is not None:
                skipped += 1
                continue
            ver = dict(ver_clean)
            ver.update({
                "imported": True,
                "imported_ts": now,
                "original_trust": orig_trust,
                "original_source": orig_source,
                "import_hash": import_hash,
            })
            env_json = safe_payload_json(env_clean, max_total=8000)
            ver_json = safe_payload_json(ver, max_total=8000)
            cur = conn.execute(
                "INSERT INTO experiences(kind,statement,scope,environment_json,verification_json,"
                "source,trust,created_ts) VALUES(?,?,?,?,?,?,'untrusted',?)",
                (kind, statement, scope, env_json, ver_json, "import", now),
            )
            imported.append(int(cur.lastrowid))
    return {"imported": len(imported), "skipped": skipped, "ids": imported, "trust": "untrusted"}


def _context_lessons(conn: sqlite3.Connection, project_id: int) -> tuple[list[sqlite3.Row], list[sqlite3.Row], int]:
    confirmed = conn.execute(
        "SELECT id, key, scope, project_id, statement, status FROM lessons"
        " WHERE (scope='global' OR (scope='project' AND project_id=?)) AND status='confirmed'"
        " ORDER BY CASE WHEN scope='project' THEN 0 ELSE 1 END, updated_ts DESC, id DESC LIMIT 3",
        (project_id,),
    ).fetchall()
    disputed = conn.execute(
        "SELECT id, key, scope, project_id, statement, status FROM lessons"
        " WHERE (scope='global' OR (scope='project' AND project_id=?)) AND status='disputed'"
        " ORDER BY CASE WHEN scope='project' THEN 0 ELSE 1 END, updated_ts DESC, id DESC LIMIT 5",
        (project_id,),
    ).fetchall()
    candidate_count = int(conn.execute(
        "SELECT COUNT(*) AS n FROM lessons"
        " WHERE (scope='global' OR (scope='project' AND project_id=?)) AND status='candidate'",
        (project_id,),
    ).fetchone()["n"])
    return confirmed, disputed, candidate_count


def reflect_feedback(conn: sqlite3.Connection, *, session_id: str | None = None,
                     cwd: str | None = None, now: float | None = None) -> dict[str, Any]:
    """Reflection Engine: turn categorized feedback patterns into lesson candidates / disputed evidence."""
    now = now if now is not None else now_ts()
    result: dict[str, Any] = {
        "learning_enabled": learning_enabled(conn),
        "skipped": None,
        "processed": 0,
        "created": [],
        "updated": [],
        "disputed": [],
        "evidence_added": 0,
        "skipped_rejected": 0,
    }
    if not result["learning_enabled"]:
        result["skipped"] = "learning_disabled"
        return result

    project_id: int | None = None
    if session_id:
        srow = get_session(conn, session_id)
        if srow is not None:
            project_id = int(srow["project_id"])
        elif cwd:
            proj = find_project(conn, cwd)
            project_id = int(proj["id"]) if proj is not None else None
        if project_id is not None:
            prow = conn.execute("SELECT root FROM projects WHERE id=?", (project_id,)).fetchone()
            if prow is not None and project_tracking_disabled(conn, prow["root"]):
                result["skipped"] = "project_disabled"
                return result

    disabled_projects: set[int] = set()
    if not session_id or project_id is None:
        for prow in conn.execute("SELECT id, root FROM projects").fetchall():
            if project_tracking_disabled(conn, prow["root"]):
                disabled_projects.add(int(prow["id"]))

    try:
        rec_tasks = int(get_setting(conn, "learning.recurrence_tasks", default=2))
    except Exception:
        rec_tasks = 2
    try:
        rec_sessions = int(get_setting(conn, "learning.recurrence_sessions", default=2))
    except Exception:
        rec_sessions = 2
    rec_tasks = max(1, rec_tasks)
    rec_sessions = max(1, rec_sessions)

    if session_id and project_id is not None:
        rows = conn.execute(
            "SELECT * FROM feedback WHERE project_id=? AND source!='auto' AND category!='unclassified'"
            " ORDER BY ts, id", (project_id,)
        ).fetchall()
    elif session_id:
        rows = conn.execute(
            "SELECT * FROM feedback WHERE session_id=? AND source!='auto' AND category!='unclassified'"
            " ORDER BY ts, id", (session_id,)
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM feedback WHERE source!='auto' AND category!='unclassified' ORDER BY ts, id"
        ).fetchall()
    rows = [r for r in rows if r["project_id"] is None or int(r["project_id"]) not in disabled_projects]

    grouped: dict[str, list[sqlite3.Row]] = {}
    for r in rows:
        key = _feedback_lesson_key(r["category"], r["reason"])
        if not key.split(".", 1)[1]:
            continue
        grouped.setdefault(key, []).append(r)
    result["processed"] = sum(len(v) for v in grouped.values())

    created: list[dict[str, Any]] = []
    updated: list[dict[str, Any]] = []
    disputed: list[int] = []
    evidence_added = 0
    skipped_rejected = 0

    with write_txn(conn):
        for key in sorted(grouped):
            frows = grouped[key]
            pids = {int(r["project_id"]) for r in frows if r["project_id"] is not None}
            if session_id and project_id is not None:
                scope, scope_pid = "project", int(project_id)
            elif len(pids) >= 2:
                scope, scope_pid = "global", None
            elif len(pids) == 1:
                scope, scope_pid = "project", next(iter(pids))
            else:
                scope, scope_pid = "global", None

            if scope == "project":
                existing = conn.execute(
                    "SELECT * FROM lessons WHERE key=? AND scope='project' AND project_id=?"
                    " AND status IN ('candidate','confirmed','disputed') ORDER BY id LIMIT 1",
                    (key, scope_pid),
                ).fetchone()
            else:
                existing = conn.execute(
                    "SELECT * FROM lessons WHERE key=? AND scope='global'"
                    " AND status IN ('candidate','confirmed','disputed') ORDER BY id LIMIT 1",
                    (key,),
                ).fetchone()

            if existing is not None:
                lid = int(existing["id"])
                sig_rows = conn.execute(
                    "SELECT f.signal FROM lesson_evidence le JOIN feedback f ON f.id=le.feedback_id"
                    " WHERE le.lesson_id=? AND le.kind='feedback' AND le.effect='supports'", (lid,)
                ).fetchall()
                neg = sum(1 for r in sig_rows if r["signal"] == "negative")
                pos = sum(1 for r in sig_rows if r["signal"] and r["signal"] != "negative")
                polarity = "negative" if neg > pos else "positive"
                changed = False
                for f in frows:
                    already = conn.execute(
                        "SELECT 1 FROM lesson_evidence WHERE lesson_id=? AND feedback_id=? LIMIT 1",
                        (lid, int(f["id"])),
                    ).fetchone()
                    if already is not None:
                        continue
                    if f["signal"] == "negative":
                        effect = "contradicts" if polarity != "negative" else "supports"
                    elif f["signal"] == "positive":
                        effect = "contradicts" if polarity == "negative" else "supports"
                    else:
                        effect = "supports"
                    cur = conn.execute(
                        "INSERT OR IGNORE INTO lesson_evidence(lesson_id,kind,feedback_id,effect,task_id,"
                        "session_id,project_id,added_ts) VALUES(?, 'feedback', ?, ?, ?, ?, ?, ?)",
                        (lid, int(f["id"]), effect, f["task_id"], f["session_id"], f["project_id"], now),
                    )
                    if cur.rowcount:
                        changed = True
                        evidence_added += 1
                        if effect == "contradicts":
                            if _mark_lesson_disputed(conn, lid, "reflection", now):
                                disputed.append(lid)
                if changed:
                    _recount_lesson(conn, lid, now)
                    conn.execute("UPDATE lessons SET last_seen_ts=?, updated_ts=? WHERE id=?",
                                 (now, now, lid))
                    updated.append({"id": lid, "key": key, "scope": scope, "project_id": scope_pid})
                continue

            if scope == "project":
                rejected = conn.execute(
                    "SELECT * FROM lessons WHERE key=? AND scope='project' AND project_id=? AND status='rejected'"
                    " ORDER BY COALESCE(rejected_ts, 0) DESC, id DESC LIMIT 1",
                    (key, scope_pid),
                ).fetchone()
            else:
                rejected = conn.execute(
                    "SELECT * FROM lessons WHERE key=? AND scope='global' AND status='rejected'"
                    " ORDER BY COALESCE(rejected_ts, 0) DESC, id DESC LIMIT 1",
                    (key,),
                ).fetchone()
            if rejected is not None:
                rts = float(rejected["rejected_ts"] or 0)
                has_new_user = any(
                    r["source"] == "user" and float(r["ts"] or 0) > rts for r in frows
                )
                if not has_new_user:
                    skipped_rejected += 1
                    continue

            tasks = {str(r["task_id"] or r["session_id"] or f"feedback:{r['id']}") for r in frows}
            sessions = {r["session_id"] for r in frows if r["session_id"]}
            if len(tasks) < rec_tasks or len(sessions) < rec_sessions:
                continue

            summary = ""
            for r in sorted(frows, key=lambda x: (float(x["ts"] or 0), int(x["id"]))):
                if (r["summary"] or "").strip():
                    summary = sanitize_text(r["summary"], 1000, collapse=True)
                    if summary:
                        break
            if not summary:
                cat, slug = key.split(".", 1)
                summary = sanitize_text(f"{cat}: {slug.replace('-', ' ')}", 1000, collapse=True)
            ts_values = [float(r["ts"] or now) for r in frows]
            cur = conn.execute(
                "INSERT INTO lessons(key,scope,project_id,statement,status,first_seen_ts,last_seen_ts,"
                "created_ts,updated_ts) VALUES(?,?,?,?, 'candidate', ?,?,?,?)",
                (key, scope, scope_pid, summary, min(ts_values), max(ts_values), now, now),
            )
            lid = int(cur.lastrowid)
            for f in sorted(frows, key=lambda x: (float(x["ts"] or 0), int(x["id"]))):
                cur2 = conn.execute(
                    "INSERT OR IGNORE INTO lesson_evidence(lesson_id,kind,feedback_id,effect,task_id,"
                    "session_id,project_id,added_ts) VALUES(?, 'feedback', ?, 'supports', ?, ?, ?, ?)",
                    (lid, int(f["id"]), f["task_id"], f["session_id"], f["project_id"], now),
                )
                if cur2.rowcount:
                    evidence_added += 1
            _recount_lesson(conn, lid, now)
            lrow = conn.execute("SELECT * FROM lessons WHERE id=?", (lid,)).fetchone()
            insert_event(conn, "lesson.candidate_created", {
                "lesson_id": lid, "key": key, "scope": scope, "project_id": scope_pid,
                "statement": summary, "feedback_count": len(frows),
                "distinct_tasks": int(lrow["distinct_tasks"]),
                "distinct_sessions": int(lrow["distinct_sessions"]),
                "distinct_projects": int(lrow["distinct_projects"]),
            }, project_id=scope_pid, ts=now)
            created.append({"id": lid, "key": key, "scope": scope,
                            "project_id": scope_pid, "statement": summary})

    result.update({
        "created": created, "updated": updated, "disputed": disputed,
        "evidence_added": evidence_added, "skipped_rejected": skipped_rejected,
    })
    return result


def _parse_since(raw: str | None, now: float) -> tuple[str, float | None]:
    s = str(raw or "7d").strip().lower()
    if s in ("all", "", "0", "none"):
        return "all", None
    m = re.match(r"^(\d+)\s*([smhdw])?$", s)
    if not m:
        raise EvolveError("invalid --since value (use e.g. 7d, 24h, 30m, all)")
    n = int(m.group(1))
    unit = m.group(2) or "d"
    mult = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 7 * 86400}[unit]
    return s, now - n * mult


def _session_friction_components(conn: sqlite3.Connection, session_id: str,
                                 start: float | None) -> dict[str, dict[str, Any]]:
    where = "session_id=?"
    params: list[Any] = [session_id]
    if start is not None:
        where += " AND ts>=?"
        params.append(start)
    frows = conn.execute(
        f"SELECT signal, category, reason, source FROM feedback WHERE {where}", params
    ).fetchall()
    neg = sum(1 for r in frows if r["signal"] == "negative"
              and r["source"] != "auto" and r["category"] not in ("unclassified", "friction"))
    counts = {k: 0 for k in _FRICTION_COMPONENT_WEIGHTS if k != "corrections"}
    for r in frows:
        if r["category"] != "friction":
            continue
        comp = _LESSON_FRICTION_REASONS.get(_slug_lesson_reason(r["reason"]))
        if comp:
            counts[comp] += 1
    ewhere = "session_id=? AND type='rewind.undo'"
    eparams: list[Any] = [session_id]
    if start is not None:
        ewhere += " AND ts>=?"
        eparams.append(start)
    undo = int(conn.execute(f"SELECT COUNT(*) AS n FROM events WHERE {ewhere}", eparams).fetchone()["n"])
    out: dict[str, dict[str, Any]] = {}
    corrections_score = neg * 10 + undo * 8
    out["corrections"] = {
        "count": neg, "rewind_undo": undo, "weight": 10, "rewind_undo_weight": 8,
        "score": corrections_score,
    }
    for name, weight in _FRICTION_COMPONENT_WEIGHTS.items():
        if name == "corrections":
            continue
        c = counts.get(name, 0)
        out[name] = {"count": c, "weight": weight, "score": c * weight}
    return out


def build_report_payload(conn: sqlite3.Connection, cwd: str | None, since: str | None = "7d",
                         now: float | None = None) -> dict[str, Any]:
    now = now if now is not None else now_ts()
    since_raw, start = _parse_since(since, now)
    root = resolve_project_root(cwd)
    project = find_project(conn, cwd)
    project_id = int(project["id"]) if project is not None else None
    proj_sql = " AND project_id=?" if project_id is not None else ""
    proj_params: list[Any] = [project_id] if project_id is not None else []

    def ts_filter(col: str = "ts") -> tuple[str, list[Any]]:
        if start is None:
            return "", []
        return f" AND {col}>=?", [start]

    def count_query(table: str, extra: str = "", params: list[Any] | None = None) -> int:
        tf, tp = ts_filter("ts")
        sql = f"SELECT COUNT(*) AS n FROM {table} WHERE 1=1{proj_sql}{extra}{tf}"
        return int(conn.execute(sql, (*proj_params, *(params or []), *tp)).fetchone()["n"])

    feedback_rows = conn.execute(
        "SELECT * FROM feedback WHERE 1=1" + proj_sql + (" AND ts>=?" if start is not None else "")
        + " ORDER BY ts DESC, id DESC",
        (*proj_params, *([start] if start is not None else [])),
    ).fetchall()
    by_category: dict[str, int] = {}
    by_signal: dict[str, int] = {}
    for r in feedback_rows:
        by_category[r["category"]] = by_category.get(r["category"], 0) + 1
        by_signal[r["signal"]] = by_signal.get(r["signal"], 0) + 1

    lesson_filter = " AND (scope='global' OR project_id=?)" if project_id is not None else ""
    lesson_params: list[Any] = [project_id] if project_id is not None else []

    def lessons_status(status: str) -> list[dict[str, Any]]:
        rows = conn.execute(
            "SELECT * FROM lessons WHERE status=?" + lesson_filter + " ORDER BY updated_ts DESC, id DESC",
            (status, *lesson_params),
        ).fetchall()
        return [lesson_dict(r) for r in rows]

    confirmed_lessons = lessons_status("confirmed")
    disputed_lessons = lessons_status("disputed")
    candidate_lessons = lessons_status("candidate")

    # Friction per session (window filtered) for sessions in this project.
    session_ids: set[str] = set()
    if project_id is not None:
        srows = conn.execute("SELECT id, updated_ts, created_ts FROM sessions WHERE project_id=?", (project_id,)).fetchall()
        for r in srows:
            if start is None or float(r["updated_ts"] or 0) >= start or float(r["created_ts"] or 0) >= start:
                session_ids.add(r["id"])
    for r in feedback_rows:
        if r["session_id"]:
            session_ids.add(r["session_id"])
    tf, tp = ts_filter("ts")
    ev_ids = conn.execute(
        "SELECT DISTINCT session_id FROM events WHERE type='rewind.undo' AND session_id IS NOT NULL"
        + proj_sql + tf, (*proj_params, *tp)
    ).fetchall()
    for r in ev_ids:
        session_ids.add(r["session_id"])

    by_session: list[dict[str, Any]] = []
    session_components: list[dict[str, dict[str, Any]]] = []
    for sid in sorted(session_ids):
        comps = _session_friction_components(conn, sid, start)
        score = min(100, sum(int(c["score"]) for c in comps.values()))
        session_components.append(comps)
        by_session.append({"session_id": sid, "score": score, "components": comps})
    scores = [int(s["score"]) for s in by_session]
    n_sessions = len(scores)
    avg_score = round(sum(scores) / n_sessions, 3) if n_sessions else 0.0
    med_score = round(float(statistics.median(scores)), 3) if n_sessions else 0.0
    component_agg: dict[str, dict[str, Any]] = {}
    for name, weight in _FRICTION_COMPONENT_WEIGHTS.items():
        total_count = 0
        total_score = 0
        extra_field = None
        for comps in session_components:
            c = comps[name]
            total_count += int(c["count"])
            total_score += int(c["score"])
            if name == "corrections":
                extra_field = (extra_field or 0) + int(c.get("rewind_undo", 0))
        item: dict[str, Any] = {
            "total_count": total_count,
            "average_count": round(total_count / n_sessions, 3) if n_sessions else 0.0,
            "weight": weight,
            "average_score": round(total_score / n_sessions, 3) if n_sessions else 0.0,
        }
        if name == "corrections":
            item["rewind_undo_count"] = int(extra_field or 0)
            item["rewind_undo_weight"] = 8
        component_agg[name] = item

    resync = sync_summary(conn)
    return {
        "project": ({"id": project_id, "root": project["root"], "name": project["name"]}
                    if project is not None else
                    {"id": None, "root": root, "name": os.path.basename(root) or root}),
        "generated_ts": now,
        "since": since_raw,
        "window": {"start_ts": start, "end_ts": now,
                   "seconds": None if start is None else int(now - start)},
        "learning_enabled": learning_enabled(conn),
        "counts": {
            "sessions": n_sessions,
            "snapshots": count_query("session_snapshots"),
            "decisions_active": int(conn.execute(
                "SELECT COUNT(*) AS n FROM decisions WHERE status='active'" + proj_sql,
                proj_params,
            ).fetchone()["n"]),
            "feedback": len(feedback_rows),
            "feedback_negative": sum(1 for r in feedback_rows
                                     if r["signal"] == "negative" and r["source"] != "auto"),
            "lessons_confirmed": len(confirmed_lessons),
            "lessons_disputed": len(disputed_lessons),
            "lessons_candidates": len(candidate_lessons),
            "events": count_query("events"),
            "rewind_undo": int(conn.execute(
                "SELECT COUNT(*) AS n FROM events WHERE type='rewind.undo'" + proj_sql + tf,
                (*proj_params, *tp),
            ).fetchone()["n"]),
        },
        "feedback": {
            "total": len(feedback_rows),
            "by_category": by_category,
            "by_signal": by_signal,
            "recent": [{
                "id": int(r["id"]), "ts": r["ts"], "session_id": r["session_id"],
                "source": r["source"], "category": r["category"], "signal": r["signal"],
                "reason": r["reason"], "summary": r["summary"],
            } for r in feedback_rows[:20]],
        },
        "lessons": {
            "confirmed": [{"id": l["id"], "key": l["key"], "scope": l["scope"],
                           "statement": l["statement"], "updated_ts": l["updated_ts"]}
                          for l in confirmed_lessons],
            "disputed": [{"id": l["id"], "key": l["key"], "scope": l["scope"],
                          "statement": l["statement"], "updated_ts": l["updated_ts"]}
                         for l in disputed_lessons],
            "candidates_count": len(candidate_lessons),
        },
        "friction": {
            "sessions": n_sessions,
            "average_score": avg_score,
            "median_score": med_score,
            "components": component_agg,
            "by_session": by_session[:100],
        },
        "sync": resync,
    }


# --------------------------------------------------------------------------- CLI command implementations


def _cwd(args: argparse.Namespace) -> str:
    return os.path.realpath(os.path.abspath(getattr(args, "cwd", None) or os.getcwd()))


def cmd_status(args: argparse.Namespace) -> int:
    conn = connect()
    cwd = _cwd(args)
    root = resolve_project_root(cwd)
    ident = identity_dict(get_identity(conn))
    project_row = find_project(conn, cwd)
    project_id = int(project_row["id"]) if project_row is not None else None
    workstreams = []
    active_decisions = 0
    understanding = None
    project_disabled = False
    latest_snapshot = None
    if project_id is not None:
        workstreams = [workstream_dict(r) for r in conn.execute(
            "SELECT * FROM workstreams WHERE project_id=? ORDER BY updated_ts DESC, id DESC",
            (project_id,),
        ).fetchall()]
        active_decisions = int(conn.execute(
            "SELECT COUNT(*) AS n FROM decisions WHERE project_id=? AND status='active'", (project_id,)
        ).fetchone()["n"])
        understanding = _load_understanding(conn, project_id)
        snap_row = conn.execute(
            "SELECT * FROM session_snapshots WHERE project_id=? ORDER BY ts DESC, id DESC LIMIT 1",
            (project_id,),
        ).fetchone()
        if snap_row is not None:
            latest_snapshot = snapshot_dict(snap_row)
    project_disabled = project_tracking_disabled(conn, root)
    learning_on = learning_enabled(conn)
    counts = {
        "sessions": int(conn.execute("SELECT COUNT(*) AS n FROM sessions").fetchone()["n"]),
        "snapshots": int(conn.execute("SELECT COUNT(*) AS n FROM session_snapshots").fetchone()["n"]),
        "decisions": int(conn.execute("SELECT COUNT(*) AS n FROM decisions").fetchone()["n"]),
        "feedback": int(conn.execute("SELECT COUNT(*) AS n FROM feedback").fetchone()["n"]),
        "lessons": int(conn.execute("SELECT COUNT(*) AS n FROM lessons").fetchone()["n"]),
        "strategies": int(conn.execute("SELECT COUNT(*) AS n FROM strategies").fetchone()["n"]),
        "evaluations": int(conn.execute("SELECT COUNT(*) AS n FROM evaluations").fetchone()["n"]),
        "experiences": int(conn.execute("SELECT COUNT(*) AS n FROM experiences").fetchone()["n"]),
        "events": int(conn.execute("SELECT COUNT(*) AS n FROM events").fetchone()["n"]),
        "telemetry": int(conn.execute("SELECT COUNT(*) AS n FROM telemetry").fetchone()["n"]),
    }
    try:
        db_bytes = os.path.getsize(db_path())
    except OSError:
        db_bytes = 0
    payload = {
        "identity": ident,
        "store": {"home": str(store_dir()), "db": str(db_path()), "db_bytes": db_bytes},
        "project": ({"id": project_id, "root": project_row["root"], "name": project_row["name"]}
                    if project_row is not None else {"id": None, "root": root,
                                                     "name": os.path.basename(root) or root}),
        "workstreams": workstreams,
        "active_decisions": active_decisions,
        "latest_snapshot": latest_snapshot,
        "understanding": understanding,
        "learning_enabled": learning_on,
        "project_disabled": project_disabled,
        "sync": sync_summary(conn),
        "counts": counts,
    }
    if args.json:
        json_dump(payload)
        return 0
    print(f"Identity: {ident['name']} v{ident['version']} ({ident['identity_id']})")
    print(f"Store: {store_dir()} ({db_bytes} bytes, sessions={counts['sessions']}, "
          f"snapshots={counts['snapshots']}, decisions={counts['decisions']}, "
          f"feedback={counts['feedback']}, lessons={counts['lessons']}, "
          f"strategies={counts['strategies']}, evaluations={counts['evaluations']}, "
          f"experiences={counts['experiences']}, "
          f"events={counts['events']}, telemetry={counts['telemetry']})")
    print(f"Project: {payload['project']['name']} ({payload['project']['root']})")
    if project_disabled:
        print("Project tracking: disabled (run 'evolve enable --project')")
    if learning_on is False:
        print("Learning: disabled")
    if workstreams:
        print("Workstreams:")
        for w in workstreams[:10]:
            nxt = f" | next: {w['next_action']}" if w.get("next_action") else ""
            print(f"  {w['key']} [{w['status']}] {w['name']} — {w['objective']}{nxt} "
                  f"(updated {fmt_time(w['updated_ts'])})")
    else:
        print("Workstreams: none")
    print(f"Active decisions: {active_decisions}")
    if understanding:
        print(_understanding_line(understanding))
    sync = payload["sync"]
    if sync["pending"] or sync["failed"]:
        print(f"Sync: {sync['pending']} pending, {sync['failed']} failed — run 'evolve sync'")
    else:
        print(f"Sync: ok (applied={sync['applied']}, reconciled={sync['reconciled']})")
    return 0


def cmd_resume(args: argparse.Namespace) -> int:
    conn = connect()
    cwd = _cwd(args)
    payload = _build_resume_payload(conn, cwd, workstream_key=args.workstream, session_id=args.session)
    if args.json:
        json_dump(payload)
    else:
        print(payload["text"])
    return 0


def cmd_workstream(args: argparse.Namespace) -> int:
    conn = connect()
    sub = args.workstream_cmd
    cwd = _cwd(args)
    if sub == "create":
        now = now_ts()
        with write_txn(conn):
            project = ensure_project(conn, cwd, now)
            name = sanitize_text(args.name, 120, collapse=True)
            if not name:
                raise EvolveError("workstream name must not be empty")
            key = validate_workstream_key(args.key) if args.key else slugify(name)
            objective = sanitize_text(args.objective or "", 500, collapse=True)
            if find_workstream(conn, int(project["id"]), key) is not None:
                raise EvolveError(f"workstream key {key!r} already exists in this project")
            cur = conn.execute(
                "INSERT INTO workstreams(project_id,key,name,objective,status,created_ts,updated_ts)"
                " VALUES(?,?,?,?,?,?,?)",
                (int(project["id"]), key, name, objective, "active", now, now),
            )
            ws_id = int(cur.lastrowid)
            attached = False
            migration = None
            if args.session:
                sess = get_session(conn, args.session)
                if sess is None:
                    sess = ensure_session(conn, args.session, int(project["id"]), now)
                elif int(sess["project_id"]) != int(project["id"]):
                    migration = migrate_session_to_project(
                        conn, args.session, int(project["id"]), now,
                        target_workstream_id=ws_id,
                    )
                    sess = get_session(conn, args.session)
                existing_ws = sess["workstream_id"]
                if existing_ws is not None and int(existing_ws) != ws_id:
                    if session_count_snapshots(conn, args.session) > 0 and not args.reassign:
                        raise EvolveError(
                            "session already has snapshots under another workstream; pass --reassign / reassign=true"
                        )
                conn.execute("UPDATE sessions SET workstream_id=?, updated_ts=? WHERE id=?",
                             (ws_id, now, args.session))
                _reassign_session_workstream(conn, args.session, ws_id,
                                             int(existing_ws) if existing_ws is not None else None, now)
                attached = True
            ws = conn.execute("SELECT * FROM workstreams WHERE id=?", (ws_id,)).fetchone()
            ws_d = workstream_dict(ws)
            payload_resume = None
            if args.session:
                payload_resume = _build_resume_payload(conn, cwd, workstream_key=key, session_id=args.session, now=now)
        payload = {"workstream": ws_d, "session_id": args.session, "attached": attached}
        if migration is not None:
            payload["migration"] = migration
        if payload_resume is not None:
            payload["resume"] = payload_resume
        if args.json:
            json_dump(payload)
        else:
            print(f"created workstream {ws_d['key']} [{ws_d['status']}] — {ws_d['name']}")
            if attached:
                print(f"attached session {args.session} to workstream {ws_d['key']}")
                if migration is not None:
                    print(_migration_line(migration))
        return 0

    if sub == "list":
        project = find_project(conn, cwd)
        if project is None:
            rows: list[sqlite3.Row] = []
        elif args.all:
            rows = conn.execute(
                "SELECT * FROM workstreams WHERE project_id=? ORDER BY updated_ts DESC, id DESC",
                (project["id"],),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM workstreams WHERE project_id=? AND status IN ('active','paused')"
                " ORDER BY updated_ts DESC, id DESC",
                (project["id"],),
            ).fetchall()
        items = [workstream_dict(r) for r in rows]
        if args.json:
            json_dump(items)
        elif not items:
            print("no workstreams")
        else:
            for w in items:
                nxt = f" | next: {w['next_action']}" if w.get("next_action") else ""
                print(f"{w['key']}  [{w['status']}]  {w['name']} — {w['objective']}{nxt}  "
                      f"(updated {fmt_time(w['updated_ts'])})")
        return 0

    if sub == "show":
        project = find_project(conn, cwd)
        if project is None:
            raise EvolveError(f"workstream {args.key!r} not found (unknown project)")
        ws = find_workstream(conn, int(project["id"]), args.key)
        if ws is None:
            raise EvolveError(f"workstream {args.key!r} not found")
        ws_d = workstream_dict(ws)
        snaps = [snapshot_dict(r) for r in conn.execute(
            "SELECT * FROM session_snapshots WHERE workstream_id=? ORDER BY ts DESC, id DESC LIMIT 5",
            (ws["id"],),
        ).fetchall()]
        sess_count = int(conn.execute("SELECT COUNT(*) AS n FROM sessions WHERE workstream_id=?",
                                      (ws["id"],)).fetchone()["n"])
        payload = {"workstream": ws_d, "snapshots": snaps, "sessions_count": sess_count}
        if args.json:
            json_dump(payload)
        else:
            print(_workstream_line(ws_d) + f" [{ws_d['status']}] (sessions={sess_count})")
            if ws_d.get("next_action"):
                print(f"Next: {ws_d['next_action']}")
            if snaps:
                print("Recent snapshots:")
                for s in snaps:
                    print(f"  #{s['id']} {fmt_time(s['ts'])} [{s['trigger']}] session={s['session_id']} "
                          f"objective={s['objective'] or '—'}")
            else:
                print("No snapshots yet.")
        return 0

    if sub == "attach":
        now = now_ts()
        migration = None
        with write_txn(conn):
            project = ensure_project(conn, cwd, now)
            ws = find_workstream(conn, int(project["id"]), args.key)
            if ws is None:
                raise EvolveError(f"workstream {args.key!r} not found in this project")
            if ws["status"] not in ("active", "paused"):
                raise EvolveError(f"cannot attach to workstream {ws['key']!r} with status {ws['status']!r}")
            sess = get_session(conn, args.session)
            if sess is None:
                sess = ensure_session(conn, args.session, int(project["id"]), now)
            elif int(sess["project_id"]) != int(project["id"]):
                migration = migrate_session_to_project(
                    conn, args.session, int(project["id"]), now,
                    target_workstream_id=int(ws["id"]),
                )
                sess = get_session(conn, args.session)
            old_ws_id = sess["workstream_id"]
            if old_ws_id is not None and int(old_ws_id) != int(ws["id"]):
                if session_count_snapshots(conn, args.session) > 0 and not args.reassign:
                    raise EvolveError(
                        "session already has snapshots under another workstream; pass --reassign / reassign=true"
                    )
            conn.execute("UPDATE sessions SET workstream_id=?, updated_ts=? WHERE id=?",
                         (ws["id"], now, args.session))
            _reassign_session_workstream(conn, args.session, int(ws["id"]),
                                         int(old_ws_id) if old_ws_id is not None else None, now)
            ws = conn.execute("SELECT * FROM workstreams WHERE id=?", (ws["id"],)).fetchone()
            ws_d = workstream_dict(ws)
            resume = _build_resume_payload(conn, cwd, workstream_key=ws_d["key"], session_id=args.session, now=now)
        payload = {"session_id": args.session, "attached": True, "workstream": ws_d, "resume": resume}
        if migration is not None:
            payload["migration"] = migration
        if args.json:
            json_dump(payload)
        else:
            print(f"attached session {args.session} to workstream {ws_d['key']} — {ws_d['name']}")
            if migration is not None:
                print(_migration_line(migration))
            print(resume["text"])
        return 0

    if sub == "update":
        if args.status is None and args.objective is None and args.next is None:
            raise EvolveError("workstream update needs at least one of --status, --objective, --next")
        now = now_ts()
        with write_txn(conn):
            project = find_project(conn, cwd)
            if project is None:
                raise EvolveError(f"workstream {args.key!r} not found (unknown project)")
            ws = find_workstream(conn, int(project["id"]), args.key)
            if ws is None:
                raise EvolveError(f"workstream {args.key!r} not found")
            status = args.status if args.status is not None else ws["status"]
            objective = (sanitize_text(args.objective, 500, collapse=True)
                         if args.objective is not None else ws["objective"])
            next_action = (sanitize_text(args.next, 200, collapse=True) if args.next is not None
                           else ws["next_action"])
            completed_ts = ws["completed_ts"]
            if status == "completed" and ws["status"] != "completed":
                completed_ts = now
            conn.execute(
                "UPDATE workstreams SET status=?, objective=?, next_action=?, completed_ts=?, updated_ts=? WHERE id=?",
                (status, objective, next_action, completed_ts, now, ws["id"]),
            )
            ws = conn.execute("SELECT * FROM workstreams WHERE id=?", (ws["id"],)).fetchone()
            ws_d = workstream_dict(ws)
        if args.json:
            json_dump(ws_d)
        else:
            print(f"updated workstream {ws_d['key']} [{ws_d['status']}] — {ws_d['name']}")
        return 0
    raise EvolveError(f"unknown workstream subcommand {sub!r}")


def cmd_decide(args: argparse.Namespace) -> int:
    conn = connect()
    cwd = _cwd(args)
    now = now_ts()
    decision = sanitize_text(args.decision, 1000, collapse=True)
    if not decision:
        raise EvolveError("decision text must not be empty")
    reasons = [sanitize_text(r, 1000, collapse=True) for r in (args.reason or []) if str(r).strip()]
    alts = [sanitize_text(a, 1000, collapse=True) for a in (args.alt or []) if str(a).strip()]
    with write_txn(conn):
        project = ensure_project(conn, cwd, now)
        project_id = int(project["id"])
        workstream_id = None
        if args.session:
            sess = get_session(conn, args.session)
            if sess is None:
                sess = ensure_session(conn, args.session, project_id, now)
            elif int(sess["project_id"]) != project_id:
                migrate_session_to_project(conn, args.session, project_id, now)
                sess = get_session(conn, args.session)
            workstream_id = sess["workstream_id"]
        old_id = None
        if args.supersedes is not None:
            old = conn.execute("SELECT * FROM decisions WHERE id=?", (args.supersedes,)).fetchone()
            if old is None:
                raise EvolveError(f"decision #{args.supersedes} does not exist")
            if int(old["project_id"]) != project_id:
                raise EvolveError(f"decision #{args.supersedes} belongs to a different project")
            if old["status"] != "active":
                raise EvolveError(f"decision #{args.supersedes} is not active (status={old['status']})")
            old_id = int(old["id"])
            conn.execute("UPDATE decisions SET status='superseded', updated_ts=? WHERE id=?", (now, old_id))
            insert_event(conn, "decision.superseded", {"decision_id": old_id, "superseded_by_session": args.session},
                         session_id=args.session, project_id=project_id, ts=now)
        cur = conn.execute(
            "INSERT INTO decisions(project_id,workstream_id,session_id,decision,reasoning_json,alternatives_json,"
            "status,supersedes,source,created_ts,updated_ts) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (project_id, workstream_id, args.session, decision,
             json.dumps(reasons, ensure_ascii=False), json.dumps(alts, ensure_ascii=False),
             "active", old_id, args.source, now, now),
        )
        new_id = int(cur.lastrowid)
        insert_event(conn, "decision.recorded", {"decision_id": new_id, "decision": decision[:300],
                                                 "supersedes": old_id, "source": args.source},
                     session_id=args.session, project_id=project_id, ts=now)
        row = conn.execute("SELECT * FROM decisions WHERE id=?", (new_id,)).fetchone()
        d = dict(row)
        d["reasoning"] = _loads_json(d.pop("reasoning_json"), [])
        d["alternatives"] = _loads_json(d.pop("alternatives_json"), [])
    if args.json:
        json_dump(d)
    else:
        print(f"saved decision #{d['id']}: {d['decision']}")
        for r in d["reasoning"]:
            print(f"  reason: {r}")
        for a in d["alternatives"]:
            print(f"  alternative: {a}")
        if old_id is not None:
            print(f"  supersedes #{old_id}")
    return 0


def cmd_decisions(args: argparse.Namespace) -> int:
    conn = connect()
    cwd = _cwd(args)
    project = find_project(conn, cwd)
    rows: list[sqlite3.Row] = []
    if project is not None:
        if args.all:
            rows = conn.execute(
                "SELECT * FROM decisions WHERE project_id=? ORDER BY updated_ts DESC, id DESC",
                (project["id"],),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM decisions WHERE project_id=? AND status='active' ORDER BY updated_ts DESC, id DESC",
                (project["id"],),
            ).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["reasoning"] = _loads_json(d.pop("reasoning_json"), [])
        d["alternatives"] = _loads_json(d.pop("alternatives_json"), [])
        out.append(d)
    if args.json:
        json_dump(out)
    elif not out:
        print("no decisions")
    else:
        for d in out:
            print(f"#{d['id']} [{d['status']}] {d['decision']}  (updated {fmt_time(d['updated_ts'])})")
            for r in d["reasoning"]:
                print(f"    reason: {r}")
            for a in d["alternatives"]:
                print(f"    alternative: {a}")
    return 0


def cmd_decision_status(args: argparse.Namespace) -> int:
    conn = connect()
    now = now_ts()
    with write_txn(conn):
        row = conn.execute("SELECT * FROM decisions WHERE id=?", (args.id,)).fetchone()
        if row is None:
            raise EvolveError(f"decision #{args.id} does not exist")
        conn.execute("UPDATE decisions SET status=?, updated_ts=? WHERE id=?", (args.status, now, args.id))
        if args.status != "active":
            insert_event(conn, "decision.superseded", {"decision_id": int(args.id), "status": args.status},
                         project_id=int(row["project_id"]), session_id=row["session_id"], ts=now)
        row = conn.execute("SELECT * FROM decisions WHERE id=?", (args.id,)).fetchone()
        d = dict(row)
        d["reasoning"] = _loads_json(d.pop("reasoning_json"), [])
        d["alternatives"] = _loads_json(d.pop("alternatives_json"), [])
    if args.json:
        json_dump(d)
    else:
        print(f"decision #{d['id']} -> {d['status']}: {d['decision']}")
    return 0


def cmd_session(args: argparse.Namespace) -> int:
    conn = connect()
    sub = args.session_cmd
    cwd = _cwd(args)
    now = now_ts()
    if sub == "update":
        provided = any(x is not None for x in (
            args.objective, args.next, args.completed, args.pending, args.blocked,
            args.task_class, args.signals_json,
        ))
        if not provided:
            raise EvolveError("session update needs at least one field to change")
        with write_txn(conn):
            project = ensure_project(conn, cwd, now)
            sess = get_session(conn, args.session)
            if sess is None:
                sess = ensure_session(conn, args.session, int(project["id"]), now)
            elif int(sess["project_id"]) != int(project["id"]):
                migrate_session_to_project(conn, args.session, int(project["id"]), now)
                sess = get_session(conn, args.session)
            manual = _loads_json(sess["manual_json"], {}) if sess["manual_json"] else {}
            if not isinstance(manual, dict):
                manual = {}
            if args.objective is not None:
                if args.objective.strip() == "":
                    manual.pop("objective", None)
                else:
                    manual["objective"] = sanitize_text(args.objective, 500, collapse=True)
            if args.next is not None:
                if args.next.strip() == "":
                    manual.pop("next_action", None)
                else:
                    manual["next_action"] = sanitize_text(args.next, 300, collapse=True)
            for key, vals in (("completed", args.completed), ("pending", args.pending), ("blocked", args.blocked)):
                if vals is not None:
                    if vals == [""]:
                        manual[key] = []
                    else:
                        manual[key] = [sanitize_text(v, 200, collapse=True) for v in vals if str(v).strip()]
            manual["updated_ts"] = now
            updates = ["manual_json=?", "updated_ts=?"]
            params: list[Any] = [json.dumps(manual, ensure_ascii=False), now]
            if args.task_class is not None:
                updates.append("task_class=?")
                params.append(sanitize_text(args.task_class, 80, collapse=True) or None)
            if args.signals_json is not None:
                try:
                    new_signals = json.loads(args.signals_json)
                except Exception as exc:
                    raise EvolveError(f"invalid --signals-json: {exc}") from exc
                if not isinstance(new_signals, dict):
                    raise EvolveError("--signals-json must be a JSON object")
                existing_signals = _loads_json(sess["task_signals_json"], {})
                if not isinstance(existing_signals, dict):
                    existing_signals = {}
                existing_signals.update(new_signals)
                updates.append("task_signals_json=?")
                params.append(json.dumps(existing_signals, ensure_ascii=False))
            params.append(args.session)
            conn.execute(f"UPDATE sessions SET {', '.join(updates)} WHERE id=?", params)
            row = get_session(conn, args.session)
            payload = session_dict(row)
        if args.json:
            json_dump(payload)
        else:
            print(f"updated session {payload['id']}" +
                  (f" [workstream={payload['workstream_id']}]" if payload.get("workstream_id") else ""))
        return 0

    if sub == "migrate":
        migrated_info = None
        with write_txn(conn):
            project = ensure_project(conn, cwd, now)
            project_id = int(project["id"])
            sess = get_session(conn, args.session)
            if sess is None:
                raise EvolveError(f"session {args.session!r} does not exist")
            target_ws = None
            if args.workstream:
                target_ws = find_workstream(conn, project_id, args.workstream)
                if target_ws is None:
                    raise EvolveError(f"workstream {args.workstream!r} not found in this project")
                if target_ws["status"] not in ("active", "paused"):
                    raise EvolveError(
                        f"cannot attach to workstream {target_ws['key']!r} with status {target_ws['status']!r}"
                    )
            if int(sess["project_id"]) != project_id:
                migrated_info = migrate_session_to_project(
                    conn, args.session, project_id, now,
                    target_workstream_id=int(target_ws["id"]) if target_ws is not None else None,
                )
                if target_ws is not None:
                    conn.execute("UPDATE sessions SET workstream_id=?, updated_ts=? WHERE id=?",
                                 (target_ws["id"], now, args.session))
                    _reassign_session_workstream(conn, args.session, int(target_ws["id"]), None, now)
            elif target_ws is not None:
                old_ws_id = sess["workstream_id"]
                if old_ws_id is not None and int(old_ws_id) != int(target_ws["id"]):
                    if session_count_snapshots(conn, args.session) > 0 and not args.reassign:
                        raise EvolveError(
                            "session already has snapshots under another workstream; pass --reassign / reassign=true"
                        )
                conn.execute("UPDATE sessions SET workstream_id=?, updated_ts=? WHERE id=?",
                             (target_ws["id"], now, args.session))
                _reassign_session_workstream(conn, args.session, int(target_ws["id"]),
                                             int(old_ws_id) if old_ws_id is not None else None, now)
            sess = get_session(conn, args.session)
            ws_row = None
            if sess["workstream_id"] is not None:
                ws_row = conn.execute("SELECT * FROM workstreams WHERE id=? AND project_id=?",
                                      (sess["workstream_id"], project_id)).fetchone()
            ws_d = workstream_dict(ws_row) if ws_row is not None else None
            resume = _build_resume_payload(conn, cwd, workstream_key=ws_d["key"] if ws_d else None,
                                           session_id=args.session, now=now)
        payload = {
            "session_id": args.session,
            "migrated": migrated_info is not None,
            "migration": migrated_info,
            "workstream": ws_d,
            "resume": resume,
        }
        if args.json:
            json_dump(payload)
        else:
            if migrated_info is not None:
                print(_migration_line(migrated_info))
            else:
                print(f"session {args.session} is already in this project")
            if ws_d is not None:
                print(f"workstream {ws_d['key']} — {ws_d['name']}")
            print(resume["text"])
        return 0

    if sub == "attach":
        migration = None
        with write_txn(conn):
            project = ensure_project(conn, cwd, now)
            ws = find_workstream(conn, int(project["id"]), args.workstream)
            if ws is None:
                raise EvolveError(f"workstream {args.workstream!r} not found in this project")
            if ws["status"] not in ("active", "paused"):
                raise EvolveError(f"cannot attach to workstream {ws['key']!r} with status {ws['status']!r}")
            sess = get_session(conn, args.session)
            if sess is None:
                sess = ensure_session(conn, args.session, int(project["id"]), now)
            elif int(sess["project_id"]) != int(project["id"]):
                migration = migrate_session_to_project(
                    conn, args.session, int(project["id"]), now,
                    target_workstream_id=int(ws["id"]),
                )
                sess = get_session(conn, args.session)
            old_ws_id = sess["workstream_id"]
            if old_ws_id is not None and int(old_ws_id) != int(ws["id"]):
                if session_count_snapshots(conn, args.session) > 0 and not args.reassign:
                    raise EvolveError(
                        "session already has snapshots under another workstream; pass --reassign / reassign=true"
                    )
            conn.execute("UPDATE sessions SET workstream_id=?, updated_ts=? WHERE id=?",
                         (ws["id"], now, args.session))
            _reassign_session_workstream(conn, args.session, int(ws["id"]),
                                         int(old_ws_id) if old_ws_id is not None else None, now)
            ws_d = workstream_dict(conn.execute("SELECT * FROM workstreams WHERE id=?", (ws["id"],)).fetchone())
        payload = {"session_id": args.session, "attached": True, "workstream": ws_d}
        if migration is not None:
            payload["migration"] = migration
        if args.json:
            json_dump(payload)
        else:
            print(f"attached session {args.session} to workstream {ws_d['key']} — {ws_d['name']}")
            if migration is not None:
                print(_migration_line(migration))
        return 0
    raise EvolveError(f"unknown session subcommand {sub!r}")


def cmd_feedback(args: argparse.Namespace) -> int:
    conn = connect()
    sub = args.feedback_cmd
    cwd = _cwd(args)
    now = now_ts()
    if sub == "add":
        category = str(args.category or "").strip().lower()
        if category not in FEEDBACK_CATEGORIES:
            raise EvolveError("invalid category; expected one of: " + ", ".join(FEEDBACK_CATEGORIES))
        signal = str(args.signal or "").strip().lower()
        if signal not in FEEDBACK_SIGNALS:
            raise EvolveError("invalid signal; expected one of: " + ", ".join(FEEDBACK_SIGNALS))
        reason_slug = _slug_lesson_reason(args.reason)
        if not reason_slug:
            raise EvolveError("reason must contain letters or digits (short slug, e.g. minimal-change)")
        source = args.source or "agent"
        summary = sanitize_text(args.summary, 300, collapse=True) if args.summary is not None else None
        if summary == "":
            summary = None
        task_id = sanitize_text(args.task_id, 100, collapse=True) if args.task_id else None
        message_id = sanitize_text(args.message_id, 200, collapse=True) if args.message_id else None
        if args.effect is not None and args.lesson is None:
            raise EvolveError("--effect requires --lesson ID")
        effect = args.effect if args.effect is not None else ("supports" if args.lesson is not None else None)
        if effect is not None and effect not in FEEDBACK_EFFECTS:
            raise EvolveError("effect must be supports or contradicts")
        with write_txn(conn):
            project = ensure_project(conn, cwd, now)
            project_id = int(project["id"])
            workstream_id = None
            if args.session:
                sess = get_session(conn, args.session)
                if sess is None:
                    sess = ensure_session(conn, args.session, project_id, now)
                elif int(sess["project_id"]) != project_id:
                    migrate_session_to_project(conn, args.session, project_id, now)
                    sess = get_session(conn, args.session)
                else:
                    conn.execute("UPDATE sessions SET updated_ts=? WHERE id=?", (now, args.session))
                workstream_id = sess["workstream_id"]
            lesson = None
            if args.lesson is not None:
                lesson = conn.execute("SELECT * FROM lessons WHERE id=?", (args.lesson,)).fetchone()
                if lesson is None:
                    raise EvolveError(f"lesson #{args.lesson} does not exist")
                if lesson["scope"] == "project" and lesson["project_id"] is not None \
                        and int(lesson["project_id"]) != project_id:
                    raise EvolveError(f"lesson #{args.lesson} belongs to a different project")
            cur = conn.execute(
                "INSERT INTO feedback(ts,session_id,project_id,workstream_id,task_id,user_message_id,"
                "source,category,signal,reason,summary,requires_validation,created_ts)"
                " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (now, args.session, project_id, workstream_id, task_id, message_id,
                 source, category, signal, reason_slug, summary, 1, now),
            )
            fid = int(cur.lastrowid)
            insert_event(conn, "feedback.recorded", {
                "feedback_id": fid, "category": category, "signal": signal, "reason": reason_slug,
                "source": source, "requires_validation": 1,
                "lesson_id": int(args.lesson) if args.lesson is not None else None,
                "effect": effect,
            }, session_id=args.session, project_id=project_id, ts=now)
            linked_effect = None
            disputed_now = False
            if lesson is not None:
                assert effect is not None
                _inserted, disputed_now = _add_feedback_evidence(
                    conn, int(args.lesson), fid, effect, task_id=task_id,
                    session_id=args.session, project_id=project_id, note=summary, ts=now,
                )
                linked_effect = effect
            row = conn.execute("SELECT * FROM feedback WHERE id=?", (fid,)).fetchone()
            out = feedback_dict(row)
            out["key"] = _feedback_lesson_key(category, reason_slug)
            if lesson is not None:
                out["lesson_id"] = int(args.lesson)
                out["effect"] = linked_effect
                out["disputed"] = disputed_now
        if args.json:
            json_dump(out)
        else:
            extra = f" -> lesson #{out['lesson_id']} ({out.get('effect')})" if lesson is not None else ""
            print(f"saved feedback #{out['id']} [{out['source']}] {out['category']}/{out['signal']} "
                  f"{out['reason']}{extra}")
        return 0

    if sub == "list":
        where: list[str] = []
        params: list[Any] = []
        if args.session:
            where.append("session_id=?")
            params.append(args.session)
        if getattr(args, "category", None):
            where.append("category=?")
            params.append(args.category)
        limit = max(1, min(1000, int(args.limit or 100)))
        sql = "SELECT * FROM feedback"
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY ts DESC, id DESC LIMIT ?"
        params.append(limit)
        rows = conn.execute(sql, params).fetchall()
        out = [feedback_dict(r) for r in rows]
        if args.json:
            json_dump(out)
        elif not out:
            print("no feedback")
        else:
            for f in out:
                summary = _collapse(f.get("summary") or "")
                print(f"#{f['id']} [{f['source']}] {f['category']}/{f['signal']} {f['reason']}"
                      + (f" — {summary}" if summary else ""))
        return 0

    raise EvolveError(f"unknown feedback subcommand {sub!r}")


def cmd_reflect(args: argparse.Namespace) -> int:
    conn = connect()
    cwd = _cwd(args) if getattr(args, "cwd", None) else None
    res = reflect_feedback(conn, session_id=getattr(args, "session", None), cwd=cwd)
    if args.json:
        json_dump(res)
    elif res.get("skipped"):
        print(f"reflect skipped: {res['skipped']}")
    else:
        print(f"reflect: processed={res['processed']} created={len(res['created'])} "
              f"updated={len(res['updated'])} disputed={len(res['disputed'])} "
              f"evidence_added={res['evidence_added']}")
        for c in res["created"]:
            print(f"  candidate #{c['id']} [{c['scope']}] {c['key']}: {c['statement']}")
        for d in res["disputed"]:
            print(f"  disputed lesson #{d}")
    return 0


def cmd_learn(args: argparse.Namespace) -> int:
    conn = connect()
    sub = args.learn_cmd
    cwd = _cwd(args) if getattr(args, "cwd", None) else os.getcwd()
    now = now_ts()

    def _fetch_lessons(where: str = "", params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
        sql = "SELECT * FROM lessons"
        if where:
            sql += " WHERE " + where
        sql += " ORDER BY updated_ts DESC, id DESC"
        return [lesson_dict(r) for r in conn.execute(sql, params).fetchall()]

    if sub == "candidates":
        out = _fetch_lessons("status IN ('candidate','disputed')")
        if args.json:
            json_dump(out)
        elif not out:
            print("no lesson candidates")
        else:
            for l in out:
                print(f"#{l['id']} [{l['status']}] {l['key']} ({l['scope']}): {l['statement']} "
                      f"(supports={l['supporting_evidence']} contradicts={l['contradicting_evidence']} "
                      f"tasks={l['distinct_tasks']} sessions={l['distinct_sessions']})")
        return 0

    if sub == "list":
        where: list[str] = []
        params: list[Any] = []
        if args.status:
            where.append("status=?")
            params.append(args.status)
        if args.scope:
            where.append("scope=?")
            params.append(args.scope)
        if args.key:
            where.append("key=?")
            params.append(args.key)
        out = _fetch_lessons(" AND ".join(where), tuple(params))
        if args.json:
            json_dump(out)
        elif not out:
            print("no lessons")
        else:
            for l in out:
                print(f"#{l['id']} [{l['status']}] {l['key']} ({l['scope']}): {l['statement']}")
        return 0

    if sub == "show":
        row = conn.execute("SELECT * FROM lessons WHERE id=?", (args.id,)).fetchone()
        if row is None:
            raise EvolveError(f"lesson #{args.id} does not exist")
        lesson = lesson_dict(row)
        evidence = _lesson_evidence_rows(conn, args.id)
        payload = {"lesson": lesson, "evidence": evidence}
        if args.json:
            json_dump(payload)
        else:
            print(f"Lesson #{lesson['id']} [{lesson['status']}] {lesson['key']} ({lesson['scope']})")
            print(f"Statement: {lesson['statement']}")
            print(f"Evidence: supports={lesson['supporting_evidence']} "
                  f"contradicts={lesson['contradicting_evidence']} tasks={lesson['distinct_tasks']} "
                  f"sessions={lesson['distinct_sessions']} projects={lesson['distinct_projects']} "
                  f"confirmations={lesson['user_confirmations']}")
            print(f"Validated: {fmt_time(lesson['last_validated_ts']) if lesson['last_validated_ts'] else '—'} | "
                  f"memo: {lesson['memo_key'] or '—'} ({lesson['memo_sync_state']})")
            if lesson.get("reject_reason"):
                print(f"Rejected: {lesson['reject_reason']}")
            for e in evidence:
                fb = e.get("feedback") or {}
                summary = _collapse(fb.get("summary") or e.get("note") or "")
                print(f"  - {e['kind']} {e['effect']} ses={e['session_id'] or '—'} "
                      f"{fb.get('category', '')} {fb.get('signal', '')} {fb.get('reason', '')}"
                      + (f": {summary}" if summary else ""))
        return 0

    if sub == "confirm":
        if getattr(args, "scope_global", False) and getattr(args, "scope_project", False):
            raise EvolveError("--global and --project are mutually exclusive")
        new_version = 0
        with write_txn(conn):
            row = conn.execute("SELECT * FROM lessons WHERE id=?", (args.id,)).fetchone()
            if row is None:
                raise EvolveError(f"lesson #{args.id} does not exist")
            if row["status"] in ("rejected", "superseded"):
                raise EvolveError(f"lesson #{args.id} cannot be confirmed (status={row['status']})")
            new_scope = row["scope"]
            new_project_id = row["project_id"]
            if getattr(args, "scope_global", False):
                new_scope, new_project_id = "global", None
            elif getattr(args, "scope_project", False):
                new_scope = "project"
                if row["project_id"] is not None:
                    new_project_id = int(row["project_id"])
                else:
                    proj = find_project(conn, cwd)
                    if proj is None:
                        raise EvolveError("no project found for --project scope")
                    new_project_id = int(proj["id"])
            if new_scope == "project" and new_project_id is None:
                raise EvolveError("project-scoped lesson requires a project")
            if new_scope != row["scope"] or new_project_id != row["project_id"]:
                if new_scope == "global":
                    conflict = conn.execute(
                        "SELECT id FROM lessons WHERE key=? AND scope='global'"
                        " AND status IN ('candidate','confirmed','disputed') AND id!=?",
                        (row["key"], args.id),
                    ).fetchone()
                else:
                    conflict = conn.execute(
                        "SELECT id FROM lessons WHERE key=? AND scope='project' AND project_id=?"
                        " AND status IN ('candidate','confirmed','disputed') AND id!=?",
                        (row["key"], new_project_id, args.id),
                    ).fetchone()
                if conflict is not None:
                    raise EvolveError(f"another active lesson #{conflict['id']} already uses this key/scope")
            if args.statement is None:
                if row["status"] == "disputed":
                    raise EvolveError("confirming a disputed lesson requires --statement")
                statement = row["statement"]
            else:
                statement = sanitize_text(args.statement, 1000, collapse=True)
                if not statement:
                    raise EvolveError("--statement must not be empty")
            if not statement:
                raise EvolveError("lesson statement must not be empty")
            conn.execute(
                "UPDATE lessons SET scope=?, project_id=?, statement=?, status='confirmed',"
                " confirmed_ts=?, rejected_ts=NULL, reject_reason=NULL, updated_ts=? WHERE id=?",
                (new_scope, new_project_id, statement, now, now, args.id),
            )
            existing_conf = conn.execute(
                "SELECT id FROM lesson_evidence WHERE lesson_id=? AND kind='user_confirmation'",
                (args.id,),
            ).fetchone()
            if existing_conf is not None:
                conn.execute(
                    "UPDATE lesson_evidence SET added_ts=?, note=?, project_id=? WHERE id=?",
                    (now, "re-confirmed by user", new_project_id, int(existing_conf["id"])),
                )
            else:
                conn.execute(
                    "INSERT INTO lesson_evidence(lesson_id,kind,effect,project_id,note,added_ts)"
                    " VALUES(?, 'user_confirmation', 'supports', ?, 'confirmed by user', ?)",
                    (args.id, new_project_id, now),
                )
            _recount_lesson(conn, args.id, now)
            row2 = conn.execute("SELECT * FROM lessons WHERE id=?", (args.id,)).fetchone()
            new_version = _snapshot_identity_version(conn, f"lesson confirmed #{args.id}", ts=now)
            _enqueue_lesson_pref_sync(conn, row2, "pref_set", now, version_tag=new_version,
                                      text=statement)
            insert_event(conn, "lesson.confirmed", {
                "lesson_id": int(args.id), "key": row2["key"], "scope": new_scope,
                "statement": statement, "memo_key": "evolve-" + str(row2["key"]),
                "identity_version": new_version,
            }, project_id=new_project_id, ts=now)
            final_row = conn.execute("SELECT * FROM lessons WHERE id=?", (args.id,)).fetchone()
        sync_res = run_sync(conn, cwd=_cwd(args) if getattr(args, "cwd", None) else None)
        ok = int(sync_res.get("failed", 0)) == 0
        final_row = conn.execute("SELECT * FROM lessons WHERE id=?", (args.id,)).fetchone()
        payload = {
            "ok": ok, "lesson": lesson_dict(final_row), "identity_version": new_version,
            "sync": sync_res,
        }
        if args.json:
            json_dump(payload)
        else:
            if ok:
                print(f"confirmed lesson #{final_row['id']} ({final_row['key']}); memo sync ok")
            else:
                print(f"confirmed locally; memo sync failed: see 'evolve sync' ({final_row['id']})")
        return 0 if ok else 1

    if sub == "reject":
        reason = sanitize_text(args.reason, 500, collapse=True)
        if not reason:
            raise EvolveError("reject requires a non-empty --reason")
        had_pref = False
        with write_txn(conn):
            row = conn.execute("SELECT * FROM lessons WHERE id=?", (args.id,)).fetchone()
            if row is None:
                raise EvolveError(f"lesson #{args.id} does not exist")
            if row["status"] == "rejected":
                raise EvolveError(f"lesson #{args.id} is already rejected")
            had_pref = row["status"] == "confirmed" or bool(row["memo_key"])
            conn.execute(
                "UPDATE lessons SET status='rejected', rejected_ts=?, reject_reason=?, updated_ts=?"
                " WHERE id=?",
                (now, reason, now, args.id),
            )
            row2 = conn.execute("SELECT * FROM lessons WHERE id=?", (args.id,)).fetchone()
            if had_pref:
                tag = _lesson_op_version_tag(conn, args.id)
                _enqueue_lesson_pref_sync(conn, row2, "pref_remove", now, version_tag=tag)
            insert_event(conn, "lesson.rejected", {
                "lesson_id": int(args.id), "key": row2["key"], "reason": reason,
                "had_memo_pref": had_pref,
            }, project_id=row2["project_id"], ts=now)
            final_row = conn.execute("SELECT * FROM lessons WHERE id=?", (args.id,)).fetchone()
        if had_pref:
            sync_res = run_sync(conn, cwd=_cwd(args) if getattr(args, "cwd", None) else None)
        else:
            sync_res = {"processed": 0, "applied": 0, "reconciled": 0, "failed": 0,
                        "skipped": 0, "ops": [], "drift": []}
        ok = int(sync_res.get("failed", 0)) == 0
        final_row = conn.execute("SELECT * FROM lessons WHERE id=?", (args.id,)).fetchone()
        payload = {"ok": ok, "lesson": lesson_dict(final_row), "had_memo_pref": had_pref,
                   "sync": sync_res}
        if args.json:
            json_dump(payload)
        else:
            print(f"rejected lesson #{final_row['id']} ({final_row['key']}): {reason}")
            if had_pref and not ok:
                print("memo pref removal sync failed; retry: evolve sync")
        return 0 if ok else 1

    raise EvolveError(f"unknown learn subcommand {sub!r}")


def cmd_report(args: argparse.Namespace) -> int:
    conn = connect()
    cwd = _cwd(args)
    payload = build_report_payload(conn, cwd, since=getattr(args, "since", "7d"))
    if args.json:
        json_dump(payload)
        return 0
    proj = payload["project"]
    counts = payload["counts"]
    fr = payload["friction"]
    print(f"Cooperation report for {proj['name']} (since {payload['since']})")
    print(f"  Sessions: {counts['sessions']} | snapshots: {counts['snapshots']} | "
          f"active decisions: {counts['decisions_active']}")
    print(f"  Feedback: {counts['feedback']} (negative {counts['feedback_negative']}) | "
          f"lessons: confirmed={counts['lessons_confirmed']} disputed={counts['lessons_disputed']} "
          f"candidates={counts['lessons_candidates']}")
    print(f"  Rewind undo: {counts['rewind_undo']} | events: {counts['events']}")
    print(f"Collaboration Friction Score: average={fr['average_score']} median={fr['median_score']} "
          f"(sessions={fr['sessions']})")
    for name, c in fr["components"].items():
        print(f"  {name}: count={c['total_count']} avg_score={c['average_score']} weight={c['weight']}")
    sync = payload["sync"]
    print(f"  Sync: pending={sync['pending']} failed={sync['failed']} applied={sync['applied']} "
          f"reconciled={sync['reconciled']}")
    return 0


def cmd_tag_task(args: argparse.Namespace) -> int:
    conn = connect()
    cwd = _cwd(args)
    now = now_ts()
    task_class = _normalize_task_class(args.task_class)
    provided: dict[str, Any] = {}
    if args.signals_json:
        try:
            parsed = json.loads(args.signals_json)
        except Exception as exc:
            raise EvolveError(f"invalid --signals-json: {exc}") from exc
        if not isinstance(parsed, dict):
            raise EvolveError("--signals-json must be a JSON object")
        for k, v in parsed.items():
            key = _normalize_signal_name(k)
            if isinstance(v, str):
                provided[key] = sanitize_text(v, 200, collapse=True)
            elif isinstance(v, (bool, int, float)) or v is None:
                provided[key] = v
            else:
                provided[key] = _clean_payload_value(v)
    provided.update(_parse_signal_args(getattr(args, "signal", None)))
    with write_txn(conn):
        project = ensure_project(conn, cwd, now)
        project_id = int(project["id"])
        sess = get_session(conn, args.session)
        if sess is None:
            sess = ensure_session(conn, args.session, project_id, now)
        elif int(sess["project_id"]) != project_id:
            migrate_session_to_project(conn, args.session, project_id, now)
            sess = get_session(conn, args.session)
        existing = _loads_json(sess["task_signals_json"], {})
        signals: dict[str, Any] = dict(existing) if isinstance(existing, dict) else {}
        signals.update(provided)
        auto = _derive_auto_task_signals(conn, sess, now)
        for k, v in auto.items():
            if v is True:
                signals[k] = True
            elif k not in signals:
                signals[k] = v
        conn.execute(
            "UPDATE sessions SET task_class=?, task_signals_json=?, updated_ts=? WHERE id=?",
            (task_class, json.dumps(signals, ensure_ascii=False, separators=(",", ":")), now, args.session),
        )
        row = get_session(conn, args.session)
        payload = session_dict(row)
        payload["auto_signals"] = auto
    if args.json:
        json_dump(payload)
    else:
        sigs = ", ".join(f"{k}={v}" for k, v in (payload.get("signals") or {}).items())
        print(f"tagged session {args.session}: task_class={task_class}" + (f" signals=[{sigs}]" if sigs else ""))
    return 0


def cmd_evaluate(args: argparse.Namespace) -> int:
    conn = connect()
    cwd = _cwd(args)
    now = now_ts()
    outcome = "success" if args.success else "failure"
    note = sanitize_text(args.note, 400, collapse=True) if args.note else None
    if note == "":
        note = None
    sess = get_session(conn, args.session)
    if sess is None:
        raise EvolveError(f"session {args.session!r} does not exist")
    project_row = conn.execute("SELECT root FROM projects WHERE id=?", (int(sess["project_id"]),)).fetchone()
    root = project_row["root"] if project_row is not None else cwd
    rw = rewind_session_info(args.session, root)
    with write_txn(conn):
        sess = get_session(conn, args.session)
        if sess is None:
            raise EvolveError(f"session {args.session!r} does not exist")
        project_id = int(sess["project_id"])
        metrics = _evaluation_metrics(conn, args.session, project_id, now, rw=rw)
        metrics["explicit_outcome"] = outcome
        metrics_json = json.dumps(metrics, ensure_ascii=False, separators=(",", ":"))
        rows = conn.execute("SELECT * FROM evaluations WHERE session_id=?", (args.session,)).fetchall()
        strategy_ids: set[int] = set()
        if rows:
            for r in rows:
                conn.execute(
                    "UPDATE evaluations SET outcome=?, note=?, metrics_json=?, updated_ts=? WHERE id=?",
                    (outcome, note, metrics_json, now, int(r["id"])),
                )
                if r["strategy_id"] is not None:
                    strategy_ids.add(int(r["strategy_id"]))
            updated = len(rows)
        else:
            signals, _auto = _effective_task_signals(conn, sess, now)
            conn.execute(
                "INSERT INTO evaluations(session_id,project_id,workstream_id,strategy_id,arm,task_class,"
                "signals_json,metrics_json,outcome,note,created_ts,updated_ts)"
                " VALUES(?,?,?,NULL,'none',?,?,?,?,?,?,?)",
                (args.session, project_id, sess["workstream_id"], sess["task_class"],
                 json.dumps(signals, ensure_ascii=False, separators=(",", ":")),
                 metrics_json, outcome, note, now, now),
            )
            updated = 1
        for sid in strategy_ids:
            success_n = int(conn.execute(
                "SELECT COUNT(*) AS n FROM evaluations WHERE strategy_id=? AND outcome='success'", (sid,)
            ).fetchone()["n"])
            conn.execute("UPDATE strategies SET verified_outcomes=?, updated_ts=? WHERE id=?",
                         (success_n, now, sid))
        evals = conn.execute("SELECT * FROM evaluations WHERE session_id=? ORDER BY id", (args.session,)).fetchall()
        payload = {
            "session_id": args.session, "outcome": outcome, "note": note,
            "updated": updated, "evaluations": [evaluation_dict(r) for r in evals],
        }
    if args.json:
        json_dump(payload)
    else:
        print(f"evaluated session {args.session}: {outcome} (updated {updated} evaluation row(s))")
    return 0


def _strategy_key(raw: Any) -> str:
    k = str(raw or "").strip().lower()
    if not re.match(r"^[a-z0-9][a-z0-9-]{0,47}$", k):
        raise EvolveError(f"invalid strategy key {raw!r}: use 1-48 chars [a-z0-9-]")
    return k


def _signal_list(values: list[str] | None) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for v in values or []:
        n = _normalize_signal_name(v)
        if n not in seen:
            seen.add(n)
            out.append(n)
    return out


def cmd_strategies(args: argparse.Namespace) -> int:
    conn = connect()
    sub = args.strategies_cmd
    now = now_ts()

    if sub == "add":
        key = _strategy_key(args.key)
        task_class = _normalize_task_class(args.task_class)
        hint = sanitize_text(args.hint, 600, collapse=True)
        if not hint:
            raise EvolveError("--hint must not be empty")
        when = _signal_list(args.when)
        avoid = _signal_list(args.avoid)
        with write_txn(conn):
            row = conn.execute(
                "SELECT COALESCE(MAX(version), 0) AS v FROM strategies WHERE key=?", (key,)
            ).fetchone()
            version = int(row["v"]) + 1
            conn.execute(
                "INSERT INTO strategies(key,version,task_class,hint_text,applicable_when_json,"
                "avoid_when_json,status,verified_outcomes,config_json,created_ts,updated_ts)"
                " VALUES(?,?,?,?,?,?,'candidate',0,'{}',?,?)",
                (key, version, task_class, hint,
                 json.dumps(when, ensure_ascii=False), json.dumps(avoid, ensure_ascii=False), now, now),
            )
            out = strategy_dict(conn.execute(
                "SELECT * FROM strategies WHERE key=? AND version=?", (key, version)
            ).fetchone())
        if args.json:
            json_dump(out)
        else:
            print(f"added strategy {key} v{version} [{out['status']}] task_class={task_class} "
                  f"when={when or '—'} avoid={avoid or '—'}")
        return 0

    if sub == "list":
        where: list[str] = []
        params: list[Any] = []
        if getattr(args, "key", None):
            where.append("key=?")
            params.append(str(args.key).strip().lower())
        if getattr(args, "status", None):
            where.append("status=?")
            params.append(args.status)
        sql = "SELECT * FROM strategies"
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY key, version DESC"
        out = [strategy_dict(r) for r in conn.execute(sql, params).fetchall()]
        if args.json:
            json_dump(out)
        elif not out:
            print("no strategies")
        else:
            for s in out:
                print(f"{s['key']} v{s['version']} [{s['status']}] task_class={s['task_class']} "
                      f"verified={s['verified_outcomes']}: {s['hint_text']}")
        return 0

    if sub == "show":
        key = str(args.key).strip().lower()
        if getattr(args, "version", None) is not None:
            rows = conn.execute("SELECT * FROM strategies WHERE key=? AND version=?",
                                (key, args.version)).fetchall()
        else:
            rows = conn.execute("SELECT * FROM strategies WHERE key=? ORDER BY version DESC", (key,)).fetchall()
        if not rows:
            raise EvolveError(f"strategy {key!r} not found")
        versions = [strategy_dict(r) for r in rows]
        payload = {"key": key, "versions": versions, "latest": versions[0], "active": next(
            (v for v in versions if v["status"] == "active"), None
        ), "experiment": next((v for v in versions if v["status"] == "experiment"), None)}
        if args.json:
            json_dump(payload)
        else:
            for s in versions:
                print(f"{s['key']} v{s['version']} [{s['status']}] task_class={s['task_class']} "
                      f"verified={s['verified_outcomes']}")
                print(f"  hint: {s['hint_text']}")
                print(f"  applies when: {', '.join(s['applicable_when']) or '—'}; "
                      f"avoid: {', '.join(s['avoid_when']) or '—'}")
                if s.get("config"):
                    print(f"  config: {json.dumps(s['config'], ensure_ascii=False)}")
        return 0

    if sub == "experiment":
        esub = getattr(args, "experiment_cmd", None)
        key = str(args.key).strip().lower()
        if esub == "start":
            try:
                ratio = float(args.ratio)
            except Exception as exc:
                raise EvolveError("--ratio must be a number between 0 and 1") from exc
            if not 0.0 <= ratio <= 1.0:
                raise EvolveError("--ratio must be between 0 and 1")
            with write_txn(conn):
                if getattr(args, "version", None) is not None:
                    target = conn.execute("SELECT * FROM strategies WHERE key=? AND version=?",
                                          (key, args.version)).fetchone()
                else:
                    target = conn.execute(
                        "SELECT * FROM strategies WHERE key=? AND status='candidate'"
                        " ORDER BY version DESC LIMIT 1", (key,)
                    ).fetchone()
                if target is None:
                    raise EvolveError(f"no candidate strategy version for {key!r}")
                if target["status"] not in ("candidate",):
                    raise EvolveError(f"strategy {key} v{target['version']} is not a candidate "
                                      f"(status={target['status']})")
                salt = sanitize_text(args.salt, 200, collapse=True) if getattr(args, "salt", None) else ""
                if not salt:
                    salt = hashlib.sha256(f"{key}:{target['version']}:{now}".encode()).hexdigest()[:12]
                for other in conn.execute(
                    "SELECT * FROM strategies WHERE key=? AND status='experiment' AND id!=?",
                    (key, int(target["id"])),
                ).fetchall():
                    cfg = _loads_json(other["config_json"], {})
                    if isinstance(cfg, dict):
                        cfg.pop("experiment", None)
                    conn.execute(
                        "UPDATE strategies SET status='candidate', config_json=?, updated_ts=? WHERE id=?",
                        (json.dumps(cfg, ensure_ascii=False, separators=(",", ":")), now, int(other["id"])),
                    )
                cfg = _loads_json(target["config_json"], {})
                if not isinstance(cfg, dict):
                    cfg = {}
                cfg["experiment"] = {"ratio": ratio, "salt": salt, "started_ts": now}
                conn.execute(
                    "UPDATE strategies SET status='experiment', config_json=?, updated_ts=? WHERE id=?",
                    (json.dumps(cfg, ensure_ascii=False, separators=(",", ":")), now, int(target["id"])),
                )
                out = strategy_dict(conn.execute(
                    "SELECT * FROM strategies WHERE id=?", (int(target["id"]),)
                ).fetchone())
            if args.json:
                json_dump(out)
            else:
                print(f"strategy experiment started: {key} v{out['version']} ratio={ratio} salt={salt}")
            return 0
        if esub == "stop":
            with write_txn(conn):
                exp = conn.execute(
                    "SELECT * FROM strategies WHERE key=? AND status='experiment'"
                    " ORDER BY version DESC LIMIT 1", (key,)
                ).fetchone()
                if exp is None:
                    raise EvolveError(f"no active experiment for strategy {key!r}")
                cfg = _loads_json(exp["config_json"], {})
                if isinstance(cfg, dict):
                    cfg.pop("experiment", None)
                conn.execute(
                    "UPDATE strategies SET status='candidate', config_json=?, updated_ts=? WHERE id=?",
                    (json.dumps(cfg, ensure_ascii=False, separators=(",", ":")), now, int(exp["id"])),
                )
                active = conn.execute(
                    "SELECT * FROM strategies WHERE key=? AND status='active'"
                    " ORDER BY version DESC LIMIT 1", (key,)
                ).fetchone()
                insert_event(conn, "strategy.rolled_back", {
                    "key": key, "version": int(exp["version"]), "action": "experiment_stopped",
                    "active_version": int(active["version"]) if active is not None else None,
                }, ts=now)
                out = strategy_dict(conn.execute(
                    "SELECT * FROM strategies WHERE id=?", (int(exp["id"]),)
                ).fetchone())
            if args.json:
                json_dump(out)
            else:
                print(f"strategy experiment stopped: {key} v{out['version']} -> candidate")
            return 0
        raise EvolveError(f"unknown experiment subcommand {esub!r}")

    if sub == "promote":
        key = str(args.key).strip().lower()
        with write_txn(conn):
            if getattr(args, "version", None) is not None:
                target = conn.execute("SELECT * FROM strategies WHERE key=? AND version=?",
                                      (key, args.version)).fetchone()
            else:
                target = conn.execute(
                    "SELECT * FROM strategies WHERE key=? AND status IN ('experiment','candidate')"
                    " ORDER BY CASE WHEN status='experiment' THEN 0 ELSE 1 END, version DESC LIMIT 1",
                    (key,),
                ).fetchone()
            if target is None:
                raise EvolveError(f"no promotable strategy version for {key!r}")
            if target["status"] not in ("experiment", "candidate"):
                raise EvolveError(f"strategy {key} v{target['version']} cannot be promoted "
                                  f"(status={target['status']})")
            prev = conn.execute(
                "SELECT * FROM strategies WHERE key=? AND status='active' AND id!=?"
                " ORDER BY version DESC LIMIT 1",
                (key, int(target["id"])),
            ).fetchone()
            prev_version = int(prev["version"]) if prev is not None else None
            cfg = _loads_json(target["config_json"], {})
            if not isinstance(cfg, dict):
                cfg = {}
            cfg.pop("experiment", None)
            if prev_version is not None:
                cfg["previous_active_version"] = prev_version
            for other in conn.execute(
                "SELECT * FROM strategies WHERE key=? AND id!=? AND status IN ('active','experiment')",
                (key, int(target["id"])),
            ).fetchall():
                ocfg = _loads_json(other["config_json"], {})
                if isinstance(ocfg, dict):
                    ocfg.pop("experiment", None)
                new_status = "retired" if other["status"] == "active" else "candidate"
                conn.execute(
                    "UPDATE strategies SET status=?, config_json=?, updated_ts=? WHERE id=?",
                    (new_status, json.dumps(ocfg, ensure_ascii=False, separators=(",", ":")),
                     now, int(other["id"])),
                )
            success_n = int(conn.execute(
                "SELECT COUNT(*) AS n FROM evaluations WHERE strategy_id=? AND outcome='success'",
                (int(target["id"]),),
            ).fetchone()["n"])
            conn.execute(
                "UPDATE strategies SET status='active', config_json=?, verified_outcomes=?, updated_ts=?"
                " WHERE id=?",
                (json.dumps(cfg, ensure_ascii=False, separators=(",", ":")), success_n, now,
                 int(target["id"])),
            )
            insert_event(conn, "strategy.promoted", {
                "strategy_id": int(target["id"]), "key": key, "version": int(target["version"]),
                "previous_active_version": prev_version,
            }, ts=now)
            out = strategy_dict(conn.execute(
                "SELECT * FROM strategies WHERE id=?", (int(target["id"]),)
            ).fetchone())
        payload = {"strategy": out, "previous_active_version": prev_version}
        if args.json:
            json_dump(payload)
        else:
            print(f"promoted strategy {key} v{out['version']} -> active"
                  + (f" (previous active v{prev_version})" if prev_version is not None else ""))
        return 0

    if sub == "rollback":
        key = str(args.key).strip().lower()
        with write_txn(conn):
            exp = conn.execute(
                "SELECT * FROM strategies WHERE key=? AND status='experiment'"
                " ORDER BY version DESC LIMIT 1", (key,)
            ).fetchone()
            if exp is not None:
                cfg = _loads_json(exp["config_json"], {})
                if isinstance(cfg, dict):
                    cfg.pop("experiment", None)
                conn.execute(
                    "UPDATE strategies SET status='candidate', config_json=?, updated_ts=? WHERE id=?",
                    (json.dumps(cfg, ensure_ascii=False, separators=(",", ":")), now, int(exp["id"])),
                )
                active = conn.execute(
                    "SELECT * FROM strategies WHERE key=? AND status='active'"
                    " ORDER BY version DESC LIMIT 1", (key,)
                ).fetchone()
                insert_event(conn, "strategy.rolled_back", {
                    "key": key, "version": int(exp["version"]), "action": "experiment_stopped",
                    "active_version": int(active["version"]) if active is not None else None,
                }, ts=now)
                payload = {
                    "key": key, "action": "experiment_stopped",
                    "stopped_version": int(exp["version"]),
                    "active": strategy_dict(active) if active is not None else None,
                }
            else:
                active = conn.execute(
                    "SELECT * FROM strategies WHERE key=? AND status='active'"
                    " ORDER BY version DESC LIMIT 1", (key,)
                ).fetchone()
                if active is None:
                    raise EvolveError(f"no active strategy or experiment to roll back for {key!r}")
                cfg = _loads_json(active["config_json"], {})
                prev_version = cfg.get("previous_active_version") if isinstance(cfg, dict) else None
                new_cfg = dict(cfg) if isinstance(cfg, dict) else {}
                new_cfg.pop("previous_active_version", None)
                conn.execute(
                    "UPDATE strategies SET status='retired', config_json=?, updated_ts=? WHERE id=?",
                    (json.dumps(new_cfg, ensure_ascii=False, separators=(",", ":")), now,
                     int(active["id"])),
                )
                restored = None
                if isinstance(prev_version, int) or (isinstance(prev_version, str) and prev_version.isdigit()):
                    cand = conn.execute("SELECT * FROM strategies WHERE key=? AND version=?",
                                        (key, int(prev_version))).fetchone()
                    if cand is not None:
                        ccfg = _loads_json(cand["config_json"], {})
                        if isinstance(ccfg, dict):
                            ccfg.pop("experiment", None)
                        conn.execute(
                            "UPDATE strategies SET status='active', config_json=?, updated_ts=? WHERE id=?",
                            (json.dumps(ccfg, ensure_ascii=False, separators=(",", ":")), now,
                             int(cand["id"])),
                        )
                        restored = conn.execute("SELECT * FROM strategies WHERE id=?",
                                                (int(cand["id"]),)).fetchone()
                insert_event(conn, "strategy.rolled_back", {
                    "key": key, "from_version": int(active["version"]),
                    "to_version": int(restored["version"]) if restored is not None else None,
                    "action": "promote_rolled_back",
                }, ts=now)
                payload = {
                    "key": key, "action": "promote_rolled_back",
                    "from_version": int(active["version"]),
                    "to_version": int(restored["version"]) if restored is not None else None,
                    "active": strategy_dict(restored) if restored is not None else None,
                }
        if args.json:
            json_dump(payload)
        else:
            if payload["action"] == "experiment_stopped":
                print(f"rolled back experiment for {key} (stopped v{payload['stopped_version']})")
            else:
                print(f"rolled back strategy {key}: v{payload['from_version']} -> "
                      + (f"v{payload['to_version']}" if payload["to_version"] is not None else "no active hint"))
        return 0

    if sub == "report":
        key = getattr(args, "key", None)
        payload = build_strategy_report_payload(conn, key=key, min_sample=getattr(args, "min_sample", None))
        if args.json:
            json_dump(payload)
        elif not payload["strategies"]:
            print("no strategy evaluations")
        else:
            print(f"Strategy report (min_sample={payload['min_sample']})")
            for s in payload["strategies"]:
                print(f"{s['key']} v{s['version']} [{s['status']}] task_class={s['task_class']} "
                      f"verified={s['verified_outcomes']}"
                      + (" (small sample)" if s["small_sample"] else ""))
                for arm, agg in s["arms"].items():
                    m = agg["metrics"]
                    fs = m.get("friction_score", {}).get("avg")
                    print(f"  {arm}: n={agg['n']} outcomes={agg['outcomes']} "
                          f"success_rate={agg['success_rate']} friction_avg={fs}")
                for ctx in s["by_context"]:
                    arms_txt = ", ".join(f"{a}=n{a_agg['n']}" for a, a_agg in ctx["arms"].items())
                    print(f"  context task_class={ctx['task_class']} signals="
                          f"{json.dumps(ctx['signals'], ensure_ascii=False, sort_keys=True)} "
                          f"[{arms_txt}]" + (" small sample" if ctx["small_sample"] else ""))
        return 0

    raise EvolveError(f"unknown strategies subcommand {sub!r}")


def cmd_experience(args: argparse.Namespace) -> int:
    conn = connect()
    sub = args.experience_cmd
    now = now_ts()
    if sub == "add":
        raw_statement = getattr(args, "statement", None) or getattr(args, "statement_opt", None)
        if raw_statement is None or not str(raw_statement).strip():
            raise EvolveError("experience add requires a statement")
        statement = sanitize_text(raw_statement, 2000, collapse=True)
        if not statement:
            raise EvolveError("experience statement must not be empty")
        kind = _normalize_experience_token(getattr(args, "kind", None), "kind", "experience")
        scope = _normalize_experience_token(getattr(args, "scope", None), "scope", "global")
        trust = getattr(args, "trust", None) or "local_verified"
        if trust not in EXPERIENCE_TRUST:
            raise EvolveError("trust must be local_verified or untrusted")
        source = sanitize_text(getattr(args, "source", None) or "local", 100, collapse=True) or "local"
        env = _parse_json_object(getattr(args, "environment", None), "environment")
        ver = _parse_json_object(getattr(args, "verification", None), "verification")
        ver.setdefault("method", "cli")
        ver.setdefault("trust", trust)
        ver.setdefault("recorded_ts", now)
        env_json = safe_payload_json(env, max_total=8000)
        ver_json = safe_payload_json(ver, max_total=8000)
        with write_txn(conn):
            cur = conn.execute(
                "INSERT INTO experiences(kind,statement,scope,environment_json,verification_json,"
                "source,trust,created_ts) VALUES(?,?,?,?,?,?,?,?)",
                (kind, statement, scope, env_json, ver_json, source, trust, now),
            )
            eid = int(cur.lastrowid)
            out = experience_dict(conn.execute("SELECT * FROM experiences WHERE id=?", (eid,)).fetchone())
        if args.json:
            json_dump(out)
        else:
            print(f"saved experience #{out['id']} [{out['trust']}] {out['kind']}: {out['statement']}")
        return 0

    if sub == "list":
        where: list[str] = []
        params: list[Any] = []
        if getattr(args, "trust", None):
            where.append("trust=?")
            params.append(args.trust)
        if getattr(args, "kind", None):
            where.append("kind=?")
            params.append(_normalize_experience_token(args.kind, "kind", "experience"))
        if getattr(args, "scope", None):
            where.append("scope=?")
            params.append(_normalize_experience_token(args.scope, "scope", "global"))
        sql = "SELECT * FROM experiences"
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY created_ts DESC, id DESC"
        out = [experience_dict(r) for r in conn.execute(sql, params).fetchall()]
        if args.json:
            json_dump(out)
        elif not out:
            print("no experiences")
        else:
            for e in out:
                print(f"#{e['id']} [{e['trust']}] {e['kind']}/{e['scope']} ({e['source']}): {e['statement']}")
        return 0

    if sub == "show":
        row = conn.execute("SELECT * FROM experiences WHERE id=?", (args.id,)).fetchone()
        if row is None:
            raise EvolveError(f"experience #{args.id} does not exist")
        out = experience_dict(row)
        if args.json:
            json_dump(out)
        else:
            print(f"Experience #{out['id']} [{out['trust']}] kind={out['kind']} scope={out['scope']} "
                  f"source={out['source']} created={fmt_time(out['created_ts'])}")
            print(f"Statement: {out['statement']}")
            if out["environment"]:
                print("Environment: " + json.dumps(out["environment"], ensure_ascii=False))
            if out["verification"]:
                print("Verification: " + json.dumps(out["verification"], ensure_ascii=False))
        return 0

    if sub == "verify":
        note = sanitize_text(args.note, 500, collapse=True) if getattr(args, "note", None) else None
        with write_txn(conn):
            row = conn.execute("SELECT * FROM experiences WHERE id=?", (args.id,)).fetchone()
            if row is None:
                raise EvolveError(f"experience #{args.id} does not exist")
            ver = _loads_json(row["verification_json"], {})
            if not isinstance(ver, dict):
                ver = {}
            ver.update({"verified_ts": now, "verified_by": "user_cli", "trust": "local_verified"})
            if note:
                ver["verification_note"] = note
            conn.execute(
                "UPDATE experiences SET trust='local_verified', verification_json=? WHERE id=?",
                (safe_payload_json(ver, max_total=8000), args.id),
            )
            out = experience_dict(conn.execute("SELECT * FROM experiences WHERE id=?", (args.id,)).fetchone())
        if args.json:
            json_dump(out)
        else:
            print(f"verified experience #{out['id']} locally: {out['statement']}")
        return 0

    raise EvolveError(f"unknown experience subcommand {sub!r}")


def cmd_import_experiences(args: argparse.Namespace) -> int:
    conn = connect()
    try:
        with open(args.file, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except OSError as exc:
        raise EvolveError(f"cannot read {args.file}: {exc}") from exc
    except Exception as exc:
        raise EvolveError(f"invalid experiences JSON: {exc}") from exc
    payload = _import_experiences_bundle(conn, data)
    if args.json:
        json_dump(payload)
    else:
        print(f"imported {payload['imported']} experience(s) as untrusted (skipped {payload['skipped']})")
    return 0


def _identity_version_rows(conn: sqlite3.Connection, include_profile: bool = False) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT version, ts, reason, profile_json FROM identity_versions WHERE identity_id=?"
        " ORDER BY version DESC",
        (PRIMARY_IDENTITY,),
    ).fetchall()
    out: list[dict[str, Any]] = []
    for r in rows:
        item: dict[str, Any] = {"version": int(r["version"]), "ts": r["ts"], "reason": r["reason"]}
        if include_profile:
            item["profile"] = _loads_json(r["profile_json"], {})
        out.append(item)
    return out


def _parse_property_value(raw: str) -> Any:
    v = raw.strip()
    if not v:
        return ""
    low = v.lower()
    if low == "true":
        return True
    if low == "false":
        return False
    try:
        parsed = json.loads(v)
    except Exception:
        return sanitize_text(v, 200, collapse=True)
    return _clean_payload_value(parsed)


def cmd_identity(args: argparse.Namespace) -> int:
    conn = connect()
    sub = getattr(args, "identity_cmd", "show")
    if sub == "show":
        ident = identity_dict(get_identity(conn))
        if args.json:
            json_dump(ident)
        else:
            print(f"{ident['name']} ({ident['identity_id']}) owner={ident['owner']} v{ident['version']}")
            for k, v in ident["properties"].items():
                print(f"  {k}: {v}")
        return 0

    if sub == "set":
        now = now_ts()
        with write_txn(conn):
            ident = get_identity(conn)
            name = (sanitize_text(args.name, 100, collapse=True)
                    if isinstance(args.name, str) and args.name.strip() else ident["name"])
            owner = (sanitize_text(args.owner, 100, collapse=True)
                     if isinstance(args.owner, str) and args.owner.strip() else ident["owner"])
            props = _loads_json(ident["properties_json"], dict(DEFAULT_IDENTITY_PROPERTIES))
            if not isinstance(props, dict):
                props = {}
            changed = False
            for item in args.property or []:
                if "=" not in item:
                    raise EvolveError("--property must be KEY=VALUE")
                k, v = item.split("=", 1)
                key_name = k.strip().lower()
                if not re.match(r"^[a-z][a-z0-9_]{0,39}$", key_name):
                    raise EvolveError(f"invalid property name {k!r}: use [a-z][a-z0-9_]{{0,39}}")
                new_val = _parse_property_value(v)
                if props.get(key_name) != new_val:
                    props[key_name] = new_val
                    changed = True
            for k in args.clear_property or []:
                key_name = str(k).strip().lower()
                if not re.match(r"^[a-z][a-z0-9_]{0,39}$", key_name):
                    raise EvolveError(f"invalid property name {k!r}")
                if key_name in props:
                    props.pop(key_name)
                    changed = True
            if name != ident["name"] or owner != ident["owner"]:
                changed = True
            if not changed:
                raise EvolveError("identity set: nothing to change (provide a new name/owner or --property)")
            conn.execute(
                "UPDATE identities SET name=?, owner=?, properties_json=?, updated_ts=? WHERE identity_id=?",
                (name, owner, json.dumps(props, ensure_ascii=False), now, PRIMARY_IDENTITY),
            )
            version = _snapshot_identity_version(conn, args.reason or "identity set", ts=now)
            insert_event(conn, "identity.updated", {
                "version": version, "name": name, "owner": owner, "properties": props,
            }, ts=now)
            ident_after = identity_dict(get_identity(conn))
        if args.json:
            json_dump(ident_after)
        else:
            print(f"{ident_after['name']} ({ident_after['identity_id']}) owner={ident_after['owner']} "
                  f"v{ident_after['version']}")
            for k, v in ident_after["properties"].items():
                print(f"  {k}: {v}")
        return 0

    if sub == "export":
        ident = identity_dict(get_identity(conn))
        payload = {
            "schema": "evolve.identity.v1",
            "exported_ts": now_ts(),
            "identity": ident,
            "versions": _identity_version_rows(conn, include_profile=True),
        }
        json_dump(payload)
        return 0

    if sub == "history":
        versions = _identity_version_rows(conn, include_profile=True)
        if args.json:
            json_dump(versions)
        elif not versions:
            print("no identity versions")
        else:
            for v in versions:
                rules = (v.get("profile") or {}).get("rules") or []
                print(f"v{v['version']}  {fmt_time(v['ts'])}  {v['reason']}  (rules={len(rules) if isinstance(rules, list) else 0})")
        return 0

    raise EvolveError(f"unknown identity subcommand {sub!r}")


def cmd_rollback_profile(args: argparse.Namespace) -> int:
    conn = connect()
    now = now_ts()
    target = conn.execute(
        "SELECT * FROM identity_versions WHERE identity_id=? AND version=?",
        (PRIMARY_IDENTITY, args.version),
    ).fetchone()
    if target is None:
        raise EvolveError(f"identity version {args.version} not found")
    target_profile = _loads_json(target["profile_json"], {})
    if not isinstance(target_profile, dict):
        target_profile = {}
    raw_rules = target_profile.get("rules") if isinstance(target_profile.get("rules"), list) else []
    target_rules = [r for r in raw_rules if isinstance(r, dict)]
    target_by: dict[int, dict[str, Any]] = {}
    for r in target_rules:
        try:
            lid = int(r.get("lesson_id"))
        except (TypeError, ValueError):
            continue
        target_by[lid] = r
    restored: list[int] = []
    reverted: list[int] = []
    old_version = 0
    new_version = 0
    with write_txn(conn):
        ident = get_identity(conn)
        old_version = int(ident["version"])
        max_row = conn.execute(
            "SELECT COALESCE(MAX(version), 0) AS v FROM identity_versions WHERE identity_id=?",
            (PRIMARY_IDENTITY,),
        ).fetchone()
        new_version = max(old_version, int(max_row["v"])) + 1
        target_ident = target_profile.get("identity") if isinstance(target_profile.get("identity"), dict) else None
        if target_ident is not None:
            t_name = sanitize_text(target_ident.get("name") or ident["name"], 100, collapse=True) or ident["name"]
            t_owner = sanitize_text(target_ident.get("owner") or ident["owner"], 100, collapse=True) or ident["owner"]
            t_props = target_ident.get("properties")
            if not isinstance(t_props, dict):
                t_props = _loads_json(ident["properties_json"], dict(DEFAULT_IDENTITY_PROPERTIES))
            conn.execute(
                "UPDATE identities SET name=?, owner=?, properties_json=?, updated_ts=? WHERE identity_id=?",
                (t_name, t_owner, json.dumps(t_props, ensure_ascii=False), now, PRIMARY_IDENTITY),
            )
        current_rows = conn.execute(
            "SELECT * FROM lessons WHERE status IN ('confirmed','disputed') ORDER BY id"
        ).fetchall()
        current_by = {int(r["id"]): r for r in current_rows}
        for lid in sorted(target_by):
            trule = target_by[lid]
            lrow = conn.execute("SELECT * FROM lessons WHERE id=?", (lid,)).fetchone()
            if lrow is None:
                continue
            t_statement = sanitize_text(trule.get("statement") or lrow["statement"], 1000, collapse=True) \
                or lrow["statement"]
            desired_key = trule.get("memo_key") or ("evolve-" + str(lrow["key"]))
            needs = (
                lrow["status"] not in ("confirmed", "disputed")
                or lrow["statement"] != t_statement
                or (lrow["memo_key"] or "") != desired_key
            )
            if not needs:
                continue
            conn.execute(
                "UPDATE lessons SET status='confirmed', statement=?, memo_key=?,"
                " confirmed_ts=COALESCE(confirmed_ts,?), rejected_ts=NULL, reject_reason=NULL,"
                " updated_ts=? WHERE id=?",
                (t_statement, desired_key, now, now, lid),
            )
            lrow = conn.execute("SELECT * FROM lessons WHERE id=?", (lid,)).fetchone()
            _enqueue_lesson_pref_sync(conn, lrow, "pref_set", now, version_tag=new_version, text=t_statement)
            restored.append(lid)
        for lid, lrow in current_by.items():
            if lid in target_by:
                continue
            conn.execute(
                "UPDATE lessons SET status='candidate', confirmed_ts=NULL, updated_ts=? WHERE id=?",
                (now, lid),
            )
            lrow2 = conn.execute("SELECT * FROM lessons WHERE id=?", (lid,)).fetchone()
            _enqueue_lesson_pref_sync(conn, lrow2, "pref_remove", now, version_tag=new_version)
            reverted.append(lid)
        after_ident = get_identity(conn)
        profile_payload = {
            "identity": {
                "name": after_ident["name"], "owner": after_ident["owner"],
                "properties": _loads_json(after_ident["properties_json"], dict(DEFAULT_IDENTITY_PROPERTIES)),
            },
            "rules": target_rules,
        }
        conn.execute(
            "UPDATE identities SET version=?, updated_ts=? WHERE identity_id=?",
            (new_version, now, PRIMARY_IDENTITY),
        )
        conn.execute(
            "INSERT INTO identity_versions(identity_id,version,ts,reason,profile_json) VALUES(?,?,?,?,?)",
            (PRIMARY_IDENTITY, new_version, now, f"rollback to v{args.version}",
             json.dumps(profile_payload, ensure_ascii=False, separators=(",", ":"))),
        )
        insert_event(conn, "profile.rolled_back", {
            "from_version": old_version, "to_version": int(args.version),
            "new_version": new_version, "restored": restored, "reverted": reverted,
        }, ts=now)
    sync_res = run_sync(conn, cwd=_cwd(args) if getattr(args, "cwd", None) else None)
    payload = {
        "identity": identity_dict(get_identity(conn)),
        "version": new_version,
        "rolled_back_to": int(args.version),
        "restored": restored,
        "reverted": reverted,
        "sync": sync_res,
        "ok": int(sync_res.get("failed", 0)) == 0,
    }
    if args.json:
        json_dump(payload)
    else:
        print(f"rolled back profile to v{args.version} as new v{new_version}: "
              f"restored={len(restored)} reverted={len(reverted)}")
        if sync_res.get("failed", 0):
            print("memo sync failed for some operations; run 'evolve sync'")
    return 0 if int(sync_res.get("failed", 0)) == 0 else 1


def cmd_understanding(args: argparse.Namespace) -> int:
    conn = connect()
    sub = args.understanding_cmd
    cwd = _cwd(args)
    now = now_ts()
    if sub == "show":
        project = find_project(conn, cwd)
        root = resolve_project_root(cwd)
        project_id = int(project["id"]) if project is not None else None
        understanding = _load_understanding(conn, project_id) if project_id is not None else None
        history = _understanding_history(conn, project_id) if (args.history and project_id is not None) else []
        payload = {
            "project": ({"id": project_id, "root": project["root"], "name": project["name"]}
                        if project is not None else
                        {"id": None, "root": root, "name": os.path.basename(root) or root}),
            "understanding": understanding,
            "history": history,
        }
        if args.json:
            json_dump(payload)
        elif understanding is None:
            print("no shared understanding set")
        else:
            print(f"Shared Understanding v{understanding['version']} (updated {fmt_time(understanding['updated_ts'])})")
            if understanding.get("vision"):
                print(f"Vision: {understanding['vision']}")
            for key, label in (("principles", "Principles"), ("priorities", "Priorities")):
                vals = []
                for item in understanding.get(key) or []:
                    text = item.get("text") if isinstance(item, dict) else str(item)
                    if text:
                        vals.append(_collapse(text))
                if vals:
                    print(f"{label}: " + "; ".join(vals))
            if understanding.get("current_focus"):
                print(f"Focus: {understanding['current_focus']}")
            qs = []
            for item in understanding.get("open_questions") or []:
                text = item.get("text") if isinstance(item, dict) else str(item)
                if text:
                    qs.append(_collapse(text))
            if qs:
                print("Open questions: " + "; ".join(qs))
            if history:
                print("History:")
                for h in history:
                    print(f"  v{h['version']} {fmt_time(h['ts'])} {h['reason']}")
        return 0

    if sub == "set":
        provided = any(x is not None for x in (
            args.vision, args.focus, args.principle, args.priority, args.question,
        ))
        if not provided:
            raise EvolveError("understanding set needs at least one field (vision/principles/priorities/focus/questions)")
        with write_txn(conn):
            project = ensure_project(conn, cwd, now)
            project_id = int(project["id"])
            old = _load_understanding(conn, project_id)
            vision = old["vision"] if old else ""
            principles = list(old["principles"]) if old else []
            priorities = list(old["priorities"]) if old else []
            focus = old["current_focus"] if old else None
            questions = list(old["open_questions"]) if old else []
            if args.vision is not None:
                vision = sanitize_text(args.vision, 1000, collapse=True)
            if args.focus is not None:
                focus_val = sanitize_text(args.focus, 300, collapse=True)
                focus = focus_val or None
            if args.principle is not None:
                vals = [sanitize_text(x, 300, collapse=True) for x in args.principle if str(x).strip()]
                principles = [{"text": v, "source": "user", "added_ts": now} for v in vals]
            if args.priority is not None:
                vals = [sanitize_text(x, 300, collapse=True) for x in args.priority if str(x).strip()]
                priorities = [{"text": v, "source": "user", "added_ts": now} for v in vals]
            if args.question is not None:
                vals = [sanitize_text(x, 300, collapse=True) for x in args.question if str(x).strip()]
                questions = [{"id": i + 1, "text": v, "status": "open", "added_ts": now}
                             for i, v in enumerate(vals)]
            version = (int(old["version"]) + 1) if old else 1
            conn.execute(
                "INSERT INTO project_understanding(project_id,vision,principles_json,priorities_json,"
                "current_focus,open_questions_json,version,updated_ts) VALUES(?,?,?,?,?,?,?,?)"
                " ON CONFLICT(project_id) DO UPDATE SET vision=excluded.vision,"
                " principles_json=excluded.principles_json, priorities_json=excluded.priorities_json,"
                " current_focus=excluded.current_focus, open_questions_json=excluded.open_questions_json,"
                " version=excluded.version, updated_ts=excluded.updated_ts",
                (project_id, vision, json.dumps(principles, ensure_ascii=False),
                 json.dumps(priorities, ensure_ascii=False), focus,
                 json.dumps(questions, ensure_ascii=False), version, now),
            )
            snapshot = {
                "vision": vision, "principles": principles, "priorities": priorities,
                "current_focus": focus, "open_questions": questions, "version": version,
                "updated_ts": now,
            }
            conn.execute(
                "INSERT INTO project_understanding_versions(project_id,version,ts,reason,snapshot_json)"
                " VALUES(?,?,?,?,?)",
                (project_id, version, now,
                 sanitize_text(args.reason or "set understanding", 200, collapse=True),
                 json.dumps(snapshot, ensure_ascii=False, separators=(",", ":"))),
            )
            insert_event(conn, "understanding.updated", {
                "version": version, "vision": vision[:160], "principles": len(principles),
                "priorities": len(priorities), "focus": focus, "questions": len(questions),
            }, project_id=project_id, ts=now)
            updated = _load_understanding(conn, project_id)
        payload = {"project": {"id": project_id, "root": project["root"], "name": project["name"]},
                   "understanding": updated, "version": updated["version"]}
        if args.json:
            json_dump(payload)
        else:
            print(f"saved Shared Understanding v{updated['version']} for {project['name']}")
        return 0

    if sub == "history":
        project = find_project(conn, cwd)
        history = _understanding_history(conn, int(project["id"])) if project is not None else []
        if args.json:
            json_dump(history)
        elif not history:
            print("no shared understanding history")
        else:
            for h in history:
                print(f"v{h['version']}  {fmt_time(h['ts'])}  {h['reason']}")
        return 0

    raise EvolveError(f"unknown understanding subcommand {sub!r}")


def cmd_profile(args: argparse.Namespace) -> int:
    conn = connect()
    cwd = _cwd(args)
    payload = _profile_payload(conn, cwd)
    if args.json:
        json_dump(payload)
        return 0
    ident = payload["identity"]
    print(f"Identity: {ident['name']} v{ident['version']} ({ident['identity_id']}) owner={ident['owner']}")
    for k, v in ident["properties"].items():
        print(f"  {k}: {v}")
    versions = payload["identity_versions"]
    if versions:
        latest = versions[0]
        print(f"Profile versions: {len(versions)} (latest v{latest['version']}: {latest['reason']})")
    prefs = payload["preferences"]
    if prefs.get("error"):
        print(f"Memo preferences: unavailable ({prefs['error']})")
    else:
        items = prefs.get("preferences") or []
        print(f"Memo preferences: {len(items)}")
        for p in items[:10]:
            scope = p.get("scope", "?")
            key = p.get("key") or "?"
            print(f"  [{scope} key={key}] {_collapse(p.get('body', ''))}")
    lessons = payload["lessons"]
    print(f"Lessons: confirmed={len(lessons['confirmed'])} disputed={len(lessons['disputed'])} "
          f"candidates={lessons['candidate_count']}")
    for l in lessons["confirmed"]:
        print(f"  #{l['id']} {l['key']}: {_collapse(l['statement'])}")
    understanding = payload.get("understanding")
    if understanding:
        uline = _understanding_line(understanding)
        if uline:
            print(uline)
    exps = payload.get("experiences") or {}
    print(f"Experiences: total={exps.get('total', 0)} local_verified={exps.get('local_verified', 0)} "
          f"untrusted={exps.get('untrusted', 0)}")
    sync = payload["sync"]
    print(f"Sync: pending={sync['pending']} failed={sync['failed']} applied={sync['applied']} "
          f"reconciled={sync['reconciled']}")
    print(f"Learning: {'on' if payload['learning_enabled'] else 'off'} | "
          f"Project tracking: {'disabled' if payload['project_disabled'] else 'enabled'}")
    return 0


def cmd_learning(args: argparse.Namespace) -> int:
    conn = connect()
    enabled = args.learning_cmd == "on"
    with write_txn(conn):
        set_setting(conn, "learning.enabled", enabled)
    payload = {"learning_enabled": enabled}
    if args.json:
        json_dump(payload)
    else:
        print(f"learning: {'on' if enabled else 'off'}")
    return 0


def cmd_tracking(args: argparse.Namespace) -> int:
    conn = connect()
    disabled = args.cmd == "disable"
    cwd = _cwd(args)
    root = resolve_project_root(cwd)
    with write_txn(conn):
        if args.project:
            set_setting(conn, "project.disabled", disabled, "project", root)
        else:
            set_setting(conn, "project.disabled", disabled, "global", "")
    payload = {
        "disabled": disabled,
        "scope": "project" if args.project else "global",
        "root": root if args.project else None,
        "project_disabled": project_tracking_disabled(conn, root),
    }
    if args.json:
        json_dump(payload)
    else:
        where = f"project {root}" if args.project else "all projects"
        print(f"tracking {where}: {'disabled' if disabled else 'enabled'}")
    return 0


def cmd_web(args: argparse.Namespace) -> int:
    root_dir = os.path.dirname(os.path.realpath(__file__))
    if root_dir not in sys.path:
        sys.path.insert(0, root_dir)
    import evolve_web  # local module in the same repository
    return int(evolve_web.serve(port=args.port, host=args.host,
                                open_browser=not args.no_open))


def cmd_snapshot(args: argparse.Namespace) -> int:
    conn = connect()
    cwd = _cwd(args)
    session_id = args.session or f"manual-{int(now_ts())}"
    trigger = args.trigger or "manual"
    result = write_snapshot(conn, session_id, cwd, trigger, source="user", digest={}, note=args.note)
    if args.json:
        json_dump({"session_id": session_id, **result})
    elif result.get("skipped") == "disabled":
        print("tracking disabled for this project (run 'evolve enable --project')")
    else:
        snap = result["snapshot"]
        if result.get("skipped"):
            print(f"snapshot unchanged (latest #{snap['id']}, trigger={snap['trigger']})")
        else:
            print(f"saved snapshot #{snap['id']} (session={session_id}, trigger={snap['trigger']}, "
                  f"objective={snap.get('objective') or '—'})")
    return 0


def cmd_events(args: argparse.Namespace) -> int:
    conn = connect()
    where: list[str] = []
    params: list[Any] = []
    if args.session:
        where.append("session_id=?")
        params.append(args.session)
    if args.type:
        where.append("type=?")
        params.append(args.type)
    sql = "SELECT * FROM events"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY ts DESC, id DESC LIMIT ?"
    params.append(max(1, min(1000, int(args.limit))))
    rows = conn.execute(sql, params).fetchall()
    items = []
    for r in rows:
        d = dict(r)
        d["payload"] = _loads_json(d.pop("payload_json"), {})
        items.append(d)
    if args.json:
        json_dump(items)
    elif not items:
        print("no events")
    else:
        for e in items:
            payload_txt = json.dumps(e["payload"], ensure_ascii=False, separators=(",", ":"))
            print(f"#{e['id']} {fmt_time(e['ts'])} {e['type']} session={e['session_id'] or '—'} {payload_txt[:200]}")
    return 0


def cmd_context(args: argparse.Namespace) -> int:
    """Public search/summary across workstreams, decisions, snapshots and understanding."""
    conn = connect()
    cwd = _cwd(args)
    project = find_project(conn, cwd)
    q = tokenize(args.query)
    results: list[dict[str, Any]] = []
    if project is not None:
        project_id = int(project["id"])
        for ws in conn.execute(
            "SELECT * FROM workstreams WHERE project_id=? AND status IN ('active','paused')"
            " ORDER BY updated_ts DESC, id DESC", (project_id,)
        ).fetchall():
            wd = workstream_dict(ws)
            hay = " ".join([wd["key"], wd["name"], wd["objective"], wd["next_action"] or ""])
            score = len(q & tokenize(hay)) if q else 1
            if score:
                results.append({
                    "type": "workstream", "id": wd["id"], "score": score,
                    "text": _workstream_line(wd) + (f"; next: {wd['next_action']}" if wd.get("next_action") else ""),
                })
            snap_rows = conn.execute(
                "SELECT * FROM session_snapshots WHERE workstream_id=? ORDER BY ts DESC, id DESC LIMIT 3",
                (ws["id"],),
            ).fetchall()
            for sr in snap_rows:
                sd = snapshot_dict(sr)
                state = sd.get("state") or {}
                hay_snap = " ".join([sd.get("objective") or "", sd.get("next_action") or "",
                                     " ".join(state.get("pending") or []), " ".join(state.get("completed") or [])])
                score = len(q & tokenize(hay_snap)) if q else 1
                if score:
                    results.append({
                        "type": "snapshot", "id": sd["id"], "score": score,
                        "session_id": sd["session_id"], "workstream_id": sd["workstream_id"],
                        "text": f"snapshot #{sd['id']} ({fmt_time(sd['ts'])}): objective={sd.get('objective') or '—'}; "
                                f"next={sd.get('next_action') or '—'}; pending={'; '.join((state.get('pending') or [])[:3]) or '—'}",
                    })
        for dr in conn.execute(
            "SELECT * FROM decisions WHERE project_id=? AND status='active' ORDER BY updated_ts DESC, id DESC",
            (project_id,),
        ).fetchall():
            d = dict(dr)
            reasons = _loads_json(d.get("reasoning_json"), [])
            alts = _loads_json(d.get("alternatives_json"), [])
            hay = " ".join([d["decision"], " ".join(reasons), " ".join(alts)])
            score = len(q & tokenize(hay)) if q else 1
            if score:
                results.append({
                    "type": "decision", "id": int(d["id"]), "score": score,
                    "text": f"decision #{d['id']}: {d['decision']} (reasons: {'; '.join(reasons) or '—'}; "
                            f"alternatives: {'; '.join(alts) or '—'})",
                })
        for lr in conn.execute(
            "SELECT * FROM lessons WHERE (scope='global' OR project_id=?)"
            " AND status IN ('confirmed','disputed','candidate')"
            " ORDER BY CASE WHEN scope='project' THEN 0 ELSE 1 END, updated_ts DESC, id DESC",
            (project_id,),
        ).fetchall():
            hay = " ".join([lr["key"] or "", lr["statement"] or "", lr["reject_reason"] or ""])
            score = len(q & tokenize(hay)) if q else 1
            if score:
                results.append({
                    "type": "lesson", "id": int(lr["id"]), "score": score,
                    "status": lr["status"], "key": lr["key"],
                    "text": f"lesson #{lr['id']} [{lr['status']}] ({lr['key']}): {lr['statement']}",
                })
        u = _load_understanding(conn, project_id)
        if u:
            ul = _understanding_line(u)
            score = len(q & tokenize(json.dumps(u, ensure_ascii=False))) if q else 1
            if score and ul:
                results.append({"type": "understanding", "id": 1, "score": score, "text": ul})
    results.sort(key=lambda r: (-int(r["score"]), str(r["type"]), -int(r["id"]) if isinstance(r["id"], int) else 0))
    results = results[: max(1, min(20, int(args.limit)))]
    payload = {"query": args.query, "results": results}
    if args.json:
        json_dump(payload)
    elif not results:
        print("no matches")
    else:
        for r in results:
            print(f"- {r['text']}")
    return 0


# --------------------------------------------------------------------------- hidden/internal commands


def cmd__context(args: argparse.Namespace) -> int:
    conn = connect()
    cwd = _cwd(args)
    result = build_context(conn, cwd=cwd, session_id=args.session, mode=args.mode,
                           budget=args.budget, query=args.query)
    if args.json:
        json_dump(result)
    else:
        sys.stdout.write(result["block"])
        if result["block"]:
            sys.stdout.write("\n")
    return 0


def cmd__compaction_state(args: argparse.Namespace) -> int:
    conn = connect()
    cwd = _cwd(args)
    sess = get_session(conn, args.session)
    proj = find_project(conn, cwd)
    if sess is not None and proj is not None and int(sess["project_id"]) != int(proj["id"]):
        with write_txn(conn):
            migrate_session_to_project(conn, args.session, int(proj["id"]), now_ts())
    text = build_compaction_state(conn, cwd, args.session, budget=args.budget)
    if text:
        sys.stdout.write(text + "\n")
    return 0


def cmd__snapshot(args: argparse.Namespace) -> int:
    conn = connect()
    cwd = _cwd(args)
    raw = ""
    if not sys.stdin.isatty():
        try:
            raw = sys.stdin.read()
        except Exception:
            raw = ""
    digest: dict[str, Any] = {}
    if raw.strip():
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                digest = parsed
        except Exception:
            digest = {}
    session_id = args.session or str(digest.get("sessionID") or digest.get("session_id") or "").strip()
    if not session_id:
        raise EvolveError("_snapshot requires sessionID in stdin digest or --session")
    trigger = args.trigger or str(digest.get("trigger") or "periodic")
    cwd_from_digest = digest.get("cwd")
    effective_cwd = cwd if os.path.isabs(cwd) and args.cwd else (
        str(cwd_from_digest) if isinstance(cwd_from_digest, str) and cwd_from_digest else cwd
    )
    source_arg = args.source or digest.get("source") or "auto"
    if source_arg == "plugin":
        source_arg = "auto"  # plugin snapshots are automatic; schema source is auto|agent|user
    if source_arg not in ("auto", "agent", "user"):
        source_arg = "auto"
    result = write_snapshot(conn, session_id, effective_cwd, trigger,
                            source=source_arg, digest=digest)
    snap = result.get("snapshot")
    json_dump({"session_id": session_id, "skipped": result.get("skipped"),
               "snapshot_id": snap["id"] if snap else None, "trigger": result["trigger"]})
    return 0


def cmd__ingest(args: argparse.Namespace) -> int:
    conn = connect()
    raw = sys.stdin.read() if not sys.stdin.isatty() else ""
    entries: list[Any] = []
    if raw.strip():
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, list):
                entries = parsed
            elif isinstance(parsed, dict):
                entries = [parsed]
        except Exception:
            for line in raw.splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    entries.append(json.loads(line))
                except Exception:
                    entries.append({"_invalid": True})
    summary = {"telemetry": 0, "evidence": 0, "dropped": 0}
    now = now_ts()
    with write_txn(conn):
        for item in entries:
            if not isinstance(item, dict) or item.get("_invalid"):
                summary["dropped"] += 1
                continue
            stream = str(item.get("stream") or "telemetry").lower()
            etype = sanitize_text(item.get("type") or "", 80, collapse=True)
            if not etype:
                summary["dropped"] += 1
                continue
            ts_val = item.get("ts")
            try:
                ts = float(ts_val) if ts_val is not None else now
            except Exception:
                ts = now
            session_id = item.get("session_id") or item.get("sessionID")
            session_id = str(session_id) if session_id else None
            project_id = item.get("project_id")
            if project_id is None and session_id:
                srow = get_session(conn, session_id)
                if srow is not None:
                    project_id = int(srow["project_id"])
            if project_id is not None:
                proj = conn.execute("SELECT root FROM projects WHERE id=?", (project_id,)).fetchone()
                if proj is not None and project_tracking_disabled(conn, proj["root"]):
                    continue
            payload = item.get("payload") if isinstance(item.get("payload"), dict) else {}
            source_event_id = item.get("source_event_id")
            source_event_id = str(source_event_id)[:200] if source_event_id else None
            payload_json = safe_payload_json(payload)
            if stream == "evidence":
                cur = conn.execute(
                    "INSERT OR IGNORE INTO events(ts,session_id,project_id,identity_id,type,payload_json,source_event_id,created_ts)"
                    " VALUES(?,?,?,?,?,?,?,?)",
                    (ts, session_id, project_id, PRIMARY_IDENTITY, etype, payload_json, source_event_id, now),
                )
                if cur.rowcount:
                    summary["evidence"] += 1
                    if etype == "rewind.undo":
                        event_id = int(cur.lastrowid)
                        already = conn.execute(
                            "SELECT id FROM feedback WHERE target_event_id=? AND source='auto'"
                            " AND reason='rewind_undo' LIMIT 1", (event_id,)
                        ).fetchone()
                        if already is None:
                            sess_row = get_session(conn, session_id) if session_id else None
                            ws_id = sess_row["workstream_id"] if sess_row is not None else None
                            task_id = str(ws_id) if ws_id is not None else session_id
                            action = _collapse(str(payload.get("action") or "undo"))[:40]
                            draft_summary = sanitize_text(f"rewind.{action}", 300, collapse=True)
                            cur_f = conn.execute(
                                "INSERT INTO feedback(ts,session_id,project_id,workstream_id,task_id,"
                                "target_event_id,source,category,signal,reason,summary,requires_validation,"
                                "created_ts) VALUES(?,?,?,?,?,?, 'auto', 'unclassified', 'negative',"
                                " 'rewind_undo', ?, 1, ?)",
                                (ts, session_id, project_id, ws_id, task_id, event_id,
                                 draft_summary, now),
                            )
                            insert_event(conn, "feedback.recorded", {
                                "feedback_id": int(cur_f.lastrowid), "category": "unclassified",
                                "signal": "negative", "reason": "rewind_undo", "source": "auto",
                                "requires_validation": 1, "target_event_id": event_id,
                            }, session_id=session_id, project_id=project_id, ts=now)
                continue
            cur = conn.execute(
                "INSERT OR IGNORE INTO telemetry(ts,session_id,project_id,type,payload_json,source_event_id)"
                " VALUES(?,?,?,?,?,?)",
                (ts, session_id, project_id, etype, payload_json, source_event_id),
            )
            if cur.rowcount:
                summary["telemetry"] += 1
    json_dump(summary)
    return 0


def cmd_sync(args: argparse.Namespace) -> int:
    conn = connect()
    summary = run_sync(conn, force=args.force, check=args.check, cwd=_cwd(args) if getattr(args, "cwd", None) else None)
    if args.json:
        json_dump(summary)
    elif args.check:
        if summary.get("ok"):
            print("sync check: memo matches all applied operations")
        else:
            print(f"sync check: {len(summary.get('drift', []))} drift(s) found")
            for d in summary.get("drift", []):
                print(f"  op #{d.get('id')} {d.get('op_key')}: {d.get('reason') or d.get('error')}")
    else:
        print(f"sync: processed={summary['processed']} applied={summary['applied']} "
              f"reconciled={summary['reconciled']} failed={summary['failed']} skipped={summary['skipped']}")
        for op in summary.get("ops", []):
            if op.get("error"):
                print(f"  op #{op['id']} {op['op_key']} {op['status']}: {op['error']}")
    if args.check:
        return 0 if summary.get("ok") else 1
    return 1 if summary.get("failed", 0) > 0 else 0


EXPORT_TABLES = (
    "identities", "identity_versions", "projects", "workstreams", "sessions",
    "session_snapshots", "decisions", "feedback", "lessons", "lesson_evidence",
    "strategies", "evaluations", "experiences", "events", "telemetry",
    "sync_operations", "project_understanding", "project_understanding_versions",
    "settings",
)

_DELETE_ALL_ORDER = (
    "lesson_evidence", "evaluations", "strategies", "experiences", "feedback",
    "lessons", "session_snapshots", "sessions", "decisions", "workstreams",
    "events", "telemetry", "sync_operations", "project_understanding_versions",
    "project_understanding", "identity_versions", "projects", "settings",
    "identities",
)


def cmd_export(args: argparse.Namespace) -> int:
    conn = connect()
    if getattr(args, "experiences", False):
        json_dump(_build_experiences_bundle(conn))
        return 0
    lines: list[str] = []
    counts: dict[str, int] = {}
    for table in EXPORT_TABLES:
        rows = conn.execute(f"SELECT * FROM {table}").fetchall()
        counts[table] = len(rows)
        for row in rows:
            lines.append(json.dumps({"table": table, "row": dict(row)}, ensure_ascii=False))
    for line in lines:
        print(line)
    if args.json:
        print(json.dumps({"exported": counts}, ensure_ascii=False))
    return 0


def cmd_import(args: argparse.Namespace) -> int:
    conn = connect()
    try:
        with open(args.file, "r", encoding="utf-8") as fh:
            content = fh.read()
    except OSError as exc:
        raise EvolveError(f"cannot read {args.file}: {exc}") from exc
    entries: list[Any] = []
    stripped = content.strip()
    if not stripped:
        entries = []
    elif stripped.startswith("["):
        try:
            parsed = json.loads(stripped)
            entries = parsed if isinstance(parsed, list) else []
        except Exception as exc:
            raise EvolveError(f"invalid JSON import: {exc}") from exc
    else:
        for line in stripped.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except Exception as exc:
                raise EvolveError(f"invalid JSONL import line: {exc}") from exc
            # Export with --json prints a trailing {"exported":...} summary line; ignore it.
            if isinstance(obj, dict) and "table" not in obj and "exported" in obj:
                continue
            entries.append(obj)
    counts: dict[str, int] = {}
    with write_txn(conn):
        for entry in entries:
            if not isinstance(entry, dict) or "table" not in entry or "row" not in entry:
                continue
            table = str(entry["table"])
            if table not in EXPORT_TABLES:
                continue
            row = entry["row"]
            if not isinstance(row, dict) or not row:
                continue
            cols = [str(r[1]) for r in conn.execute(f"PRAGMA table_info({table})").fetchall()]
            keys = [k for k in row.keys() if k in cols]
            if not keys:
                continue
            sql = f"INSERT OR REPLACE INTO {table} ({','.join(keys)}) VALUES ({','.join('?' for _ in keys)})"
            conn.execute(sql, [row[k] for k in keys])
            counts[table] = counts.get(table, 0) + 1
    if args.json:
        json_dump({"imported": counts})
    else:
        print("imported " + ", ".join(f"{k}={v}" for k, v in counts.items() if v) if counts else "imported nothing")
    return 0


def cmd_forget(args: argparse.Namespace) -> int:
    conn = connect()
    cwd = _cwd(args)
    counts: dict[str, int] = {}

    def bump(table: str, n: int) -> None:
        counts[table] = counts.get(table, 0) + int(n or 0)

    if not any((args.session, args.event is not None, args.project, args.all)):
        raise EvolveError("forget needs at least one of --session, --event, --project, --all")
    now = now_ts()
    project_forget_sync: tuple[str, bool] | None = None
    with write_txn(conn):
        if args.session:
            sid = args.session
            affected_lessons = {
                int(r["lesson_id"]) for r in conn.execute(
                    "SELECT DISTINCT lesson_id FROM lesson_evidence WHERE session_id=?", (sid,)
                ).fetchall()
            }
            event_ids = [
                int(r["id"]) for r in conn.execute(
                    "SELECT id FROM events WHERE session_id=?", (sid,)
                ).fetchall()
            ]
            if event_ids:
                marks = ",".join("?" for _ in event_ids)
                affected_lessons.update(
                    int(r["lesson_id"]) for r in conn.execute(
                        f"SELECT DISTINCT lesson_id FROM lesson_evidence WHERE event_id IN ({marks})",
                        event_ids,
                    ).fetchall()
                )
                cur = conn.execute(f"DELETE FROM lesson_evidence WHERE event_id IN ({marks})", event_ids)
                bump("lesson_evidence", cur.rowcount)
            affected_eval_strategies = {
                int(r["strategy_id"]) for r in conn.execute(
                    "SELECT DISTINCT strategy_id FROM evaluations WHERE session_id=? AND strategy_id IS NOT NULL",
                    (sid,),
                ).fetchall()
            }
            for table in ("feedback", "lesson_evidence", "evaluations", "telemetry", "events",
                          "session_snapshots"):
                cur = conn.execute(f"DELETE FROM {table} WHERE session_id=?", (sid,))
                bump(table, cur.rowcount)
            for lesson_id in affected_lessons:
                _recount_lesson(conn, lesson_id, now)
            for strat_id in affected_eval_strategies:
                sn = int(conn.execute(
                    "SELECT COUNT(*) AS n FROM evaluations WHERE strategy_id=? AND outcome='success'",
                    (strat_id,),
                ).fetchone()["n"])
                conn.execute("UPDATE strategies SET verified_outcomes=?, updated_ts=? WHERE id=?",
                             (sn, now, strat_id))
            cur = conn.execute("DELETE FROM sessions WHERE id=?", (sid,))
            bump("sessions", cur.rowcount)
            for ws in conn.execute("SELECT id FROM workstreams").fetchall():
                latest_snap = conn.execute(
                    "SELECT id, session_id FROM session_snapshots WHERE workstream_id=?"
                    " ORDER BY has_plan DESC, ts DESC, id DESC LIMIT 1",
                    (ws["id"],),
                ).fetchone()
                conn.execute(
                    "UPDATE workstreams SET last_snapshot_id=?, last_session_id=? WHERE id=?",
                    (latest_snap["id"] if latest_snap else None,
                     latest_snap["session_id"] if latest_snap else None, ws["id"]),
                )
        if args.event is not None:
            affected_lessons = {
                int(r["lesson_id"]) for r in conn.execute(
                    "SELECT DISTINCT lesson_id FROM lesson_evidence WHERE event_id=?", (args.event,)
                ).fetchall()
            }
            cur = conn.execute("DELETE FROM lesson_evidence WHERE event_id=?", (args.event,))
            bump("lesson_evidence", cur.rowcount)
            cur = conn.execute("DELETE FROM events WHERE id=?", (args.event,))
            bump("events", cur.rowcount)
            for lesson_id in affected_lessons:
                _recount_lesson(conn, lesson_id, now)
        if args.project:
            project = find_project(conn, cwd)
            if project is None:
                raise EvolveError("project not found for --project forget")
            pid = int(project["id"])
            root = project["root"]
            # Existing project-scoped sync ops are dropped; confirmed/disputed project lessons with a
            # mem pref get a fresh pref_remove outbox op (created after collecting old ids).
            old_project_op_ids: list[int] = []
            for op in conn.execute("SELECT id, payload_json, desired_state_json FROM sync_operations").fetchall():
                pr = ""
                for raw in (op["payload_json"], op["desired_state_json"]):
                    try:
                        obj = json.loads(raw)
                        pr = str(obj.get("project_root") or "")
                        if pr:
                            break
                    except Exception:
                        pass
                if pr and os.path.realpath(pr) == os.path.realpath(root):
                    old_project_op_ids.append(int(op["id"]))
            pref_remove_count = 0
            for lrow in conn.execute(
                "SELECT * FROM lessons WHERE project_id=? AND status IN ('confirmed','disputed')"
                " AND memo_key IS NOT NULL", (pid,)
            ).fetchall():
                tag = _lesson_op_version_tag(conn, int(lrow["id"]))
                _enqueue_lesson_pref_sync(conn, lrow, "pref_remove", now, version_tag=tag)
                pref_remove_count += 1
            project_forget_sync = (root, pref_remove_count > 0)
            project_lessons = {
                int(r["id"]) for r in conn.execute("SELECT id FROM lessons WHERE project_id=?", (pid,)).fetchall()
            }
            affected_global: set[int] = set()
            for r in conn.execute("SELECT DISTINCT lesson_id FROM lesson_evidence WHERE project_id=?", (pid,)).fetchall():
                lid = int(r["lesson_id"])
                if lid not in project_lessons:
                    affected_global.add(lid)
            cur = conn.execute(
                "DELETE FROM lesson_evidence WHERE project_id=? OR lesson_id IN"
                " (SELECT id FROM lessons WHERE project_id=?)", (pid, pid)
            )
            bump("lesson_evidence", cur.rowcount)
            cur = conn.execute("DELETE FROM feedback WHERE project_id=?", (pid,))
            bump("feedback", cur.rowcount)
            cur = conn.execute("DELETE FROM lessons WHERE project_id=?", (pid,))
            bump("lessons", cur.rowcount)
            for lesson_id in affected_global:
                _recount_lesson(conn, lesson_id, now)
            for table in ("telemetry", "events", "session_snapshots", "decisions", "sessions",
                          "evaluations", "project_understanding_versions", "project_understanding",
                          "workstreams"):
                if table == "project_understanding_versions":
                    cur = conn.execute("DELETE FROM project_understanding_versions WHERE project_id=?", (pid,))
                else:
                    cur = conn.execute(f"DELETE FROM {table} WHERE project_id=?", (pid,))
                bump(table, cur.rowcount)
            # Drop old sync ops belonging to this project (new pref_remove ops were created above).
            for op_id in old_project_op_ids:
                cur = conn.execute("DELETE FROM sync_operations WHERE id=?", (op_id,))
                bump("sync_operations", cur.rowcount)
            cur = conn.execute("DELETE FROM projects WHERE id=?", (pid,))
            bump("projects", cur.rowcount)
        if args.all:
            for table in _DELETE_ALL_ORDER:
                cur = conn.execute(f"DELETE FROM {table}")
                bump(table, cur.rowcount)
            ts = now
            conn.execute(
                "INSERT OR IGNORE INTO identities(identity_id,name,owner,version,properties_json,created_ts,updated_ts)"
                " VALUES(?,?,?,?,?,?,?)",
                (PRIMARY_IDENTITY, "Evolve", "reio", 1, json.dumps(DEFAULT_IDENTITY_PROPERTIES), ts, ts),
            )
            default_profile = {
                "identity": {"name": "Evolve", "owner": "reio",
                             "properties": dict(DEFAULT_IDENTITY_PROPERTIES)},
                "rules": [],
            }
            conn.execute(
                "INSERT OR IGNORE INTO identity_versions(identity_id,version,ts,reason,profile_json) VALUES(?,?,?,?,?)",
                (PRIMARY_IDENTITY, 1, ts, "initial",
                 json.dumps(default_profile, ensure_ascii=False, separators=(",", ":"))),
            )
    payload: dict[str, Any] = {"forgot": counts, "hard": bool(args.hard)}
    if project_forget_sync is not None and project_forget_sync[1]:
        payload["sync"] = run_sync(conn, cwd=project_forget_sync[0])
    if args.json:
        json_dump(payload)
    else:
        print("forgot: " + (", ".join(f"{k}={v}" for k, v in counts.items() if v) or "nothing"))
        if payload.get("sync") and payload["sync"].get("failed"):
            print("memo pref removal sync failed for some lessons; retry: evolve sync")
    return 0


def cmd_prune(args: argparse.Namespace) -> int:
    conn = connect()
    now = now_ts()
    try:
        telemetry_days = float(get_setting(conn, "telemetry.retention_days", default=14))
    except Exception:
        telemetry_days = 14.0
    try:
        events_days = float(get_setting(conn, "events.retention_days", default=365))
    except Exception:
        events_days = 365.0
    try:
        keep_per_session = int(get_setting(conn, "snapshot.keep_per_session", default=20))
    except Exception:
        keep_per_session = 20
    keep_per_session = max(1, keep_per_session)

    cut_tel = now - telemetry_days * 86400
    cut_ev = now - events_days * 86400
    cut_snap = now - events_days * 86400

    tel_ids = [int(r["id"]) for r in conn.execute(
        "SELECT id FROM telemetry WHERE ts < ?", (cut_tel,)
    ).fetchall()]

    snap_delete: list[int] = []
    for sess in conn.execute("SELECT id FROM sessions").fetchall():
        snaps = conn.execute(
            "SELECT id, ts FROM session_snapshots WHERE session_id=? ORDER BY ts DESC, id DESC",
            (sess["id"],),
        ).fetchall()
        for rank, s in enumerate(snaps):
            if rank == 0:
                continue  # never delete the newest snapshot without explicit manual action
            if rank >= keep_per_session or float(s["ts"]) < cut_snap:
                snap_delete.append(int(s["id"]))
    # Also handle orphaned snapshots whose session row is gone.
    for s in conn.execute("SELECT id, ts FROM session_snapshots ORDER BY ts DESC, id DESC").fetchall():
        if int(s["id"]) in snap_delete:
            continue
        exists = conn.execute("SELECT 1 FROM sessions WHERE id=(SELECT session_id FROM session_snapshots WHERE id=?)",
                              (s["id"],)).fetchone()
        if exists is None:
            snap_delete.append(int(s["id"]))

    ev_ids = [int(r["id"]) for r in conn.execute(
        "SELECT id FROM events WHERE ts < ?", (cut_ev,)
    ).fetchall()]

    sync_ids: list[int] = []
    for op in conn.execute(
        "SELECT id, status, updated_ts FROM sync_operations WHERE status IN ('applied','reconciled')"
    ).fetchall():
        if float(op["updated_ts"]) < cut_ev:
            sync_ids.append(int(op["id"]))

    summary = {
        "dry_run": bool(args.dry_run),
        "telemetry_deleted": len(tel_ids),
        "snapshots_deleted": len(snap_delete),
        "events_deleted": len(ev_ids),
        "sync_ops_deleted": len(sync_ids),
        "kept_latest_snapshot_per_session": True,
    }
    if not args.dry_run:
        with write_txn(conn):
            if tel_ids:
                conn.executemany("DELETE FROM telemetry WHERE id=?", [(i,) for i in tel_ids])
            if snap_delete:
                conn.executemany("DELETE FROM session_snapshots WHERE id=?", [(i,) for i in snap_delete])
                for ws in conn.execute("SELECT id FROM workstreams").fetchall():
                    latest = conn.execute(
                        "SELECT id, session_id FROM session_snapshots WHERE workstream_id=? ORDER BY ts DESC, id DESC LIMIT 1",
                        (ws["id"],),
                    ).fetchone()
                    conn.execute(
                        "UPDATE workstreams SET last_snapshot_id=?, last_session_id=? WHERE id=?",
                        (latest["id"] if latest else None, latest["session_id"] if latest else None, ws["id"]),
                    )
            if ev_ids:
                conn.executemany("DELETE FROM events WHERE id=?", [(i,) for i in ev_ids])
            if sync_ids:
                conn.executemany("DELETE FROM sync_operations WHERE id=?", [(i,) for i in sync_ids])
    if args.json:
        json_dump(summary)
    else:
        verb = "would prune" if args.dry_run else "pruned"
        print(f"{verb}: telemetry={len(tel_ids)} snapshots={len(snap_delete)} events={len(ev_ids)} "
              f"sync_ops={len(sync_ids)}")
    return 0


# --------------------------------------------------------------------------- argument parser


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="evolve",
        description="Evolve — local collaboration continuity (workstreams, snapshots, decisions, sync outbox) for OpenCode 2.",
    )
    parser.add_argument("--version", action="version", version=f"evolve {VERSION}")
    sub = parser.add_subparsers(dest="cmd", required=True)

    def add_cwd(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("--cwd", help="directory used to resolve the project root (default: cwd)")

    def add_json(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("--json", action="store_true")

    sp = sub.add_parser("status", help="identity, project, workstreams, decisions, sync and storage summary")
    add_cwd(sp); add_json(sp); sp.set_defaults(func=cmd_status)

    sp = sub.add_parser("resume", help="show the latest workstream resume with trust/drift")
    add_cwd(sp); add_json(sp)
    sp.add_argument("--workstream", help="workstream key")
    sp.add_argument("--session", help="session id (uses its attached workstream if any)")
    sp.set_defaults(func=cmd_resume)

    wsp = sub.add_parser("workstream", help="manage workstreams (long-running goals within a project)")
    wsub = wsp.add_subparsers(dest="workstream_cmd", required=True)
    p = wsub.add_parser("create", help="create a workstream (optionally attach the session)")
    p.add_argument("name", metavar="NAME"); p.add_argument("--objective", default=""); p.add_argument("--key")
    p.add_argument("--session"); p.add_argument("--reassign", action="store_true"); add_cwd(p); add_json(p)
    p.set_defaults(func=cmd_workstream)
    p = wsub.add_parser("list", help="list active/paused workstreams (or all with --all)")
    p.add_argument("--all", action="store_true"); add_cwd(p); add_json(p); p.set_defaults(func=cmd_workstream)
    p = wsub.add_parser("show", help="show a workstream with recent snapshots")
    p.add_argument("key", metavar="KEY"); add_cwd(p); add_json(p); p.set_defaults(func=cmd_workstream)
    p = wsub.add_parser("attach", help="attach a session to a workstream")
    p.add_argument("key", metavar="KEY"); p.add_argument("--session", required=True)
    p.add_argument("--reassign", action="store_true"); add_cwd(p); add_json(p); p.set_defaults(func=cmd_workstream)
    p = wsub.add_parser("update", help="update workstream status/objective/next action")
    p.add_argument("key", metavar="KEY")
    p.add_argument("--status", choices=("active", "paused", "completed", "archived"))
    p.add_argument("--objective"); p.add_argument("--next"); add_cwd(p); add_json(p)
    p.set_defaults(func=cmd_workstream)

    sp = sub.add_parser("snapshot", help="create a manual session snapshot")
    sp.add_argument("--session"); sp.add_argument("--trigger", default="manual"); sp.add_argument("--note")
    add_cwd(sp); add_json(sp); sp.set_defaults(func=cmd_snapshot)

    sp = sub.add_parser("decide", help="record a structured decision with reasoning and alternatives")
    sp.add_argument("decision", metavar="TEXT")
    sp.add_argument("--reason", action="append", default=None, metavar="TEXT")
    sp.add_argument("--alt", action="append", default=None, metavar="TEXT")
    sp.add_argument("--supersedes", type=int, metavar="ID")
    sp.add_argument("--session"); sp.add_argument("--source", choices=("agent", "user"), default="agent")
    add_cwd(sp); add_json(sp); sp.set_defaults(func=cmd_decide)

    sp = sub.add_parser("decisions", help="list active decisions (or all with --all)")
    sp.add_argument("--all", action="store_true"); add_cwd(sp); add_json(sp); sp.set_defaults(func=cmd_decisions)

    sp = sub.add_parser("decision-status", help="change a decision's status")
    sp.add_argument("id", type=int, metavar="ID")
    sp.add_argument("status", choices=("active", "superseded", "rejected"))
    add_json(sp); sp.set_defaults(func=cmd_decision_status)

    ssp = sub.add_parser("session", help="update or attach a session")
    ssub = ssp.add_subparsers(dest="session_cmd", required=True)
    p = ssub.add_parser("update", help="set session objective/next/state (manual override) or task metadata")
    p.add_argument("--session", required=True); p.add_argument("--objective"); p.add_argument("--next")
    p.add_argument("--completed", action="append", default=None, metavar="ITEM")
    p.add_argument("--pending", action="append", default=None, metavar="ITEM")
    p.add_argument("--blocked", action="append", default=None, metavar="ITEM")
    p.add_argument("--task-class"); p.add_argument("--signals-json")
    add_cwd(p); add_json(p); p.set_defaults(func=cmd_session)
    p = ssub.add_parser("migrate", help="move a session (and its snapshots/telemetry/evidence) to this project")
    p.add_argument("--session", required=True); p.add_argument("--workstream")
    p.add_argument("--reassign", action="store_true"); add_cwd(p); add_json(p); p.set_defaults(func=cmd_session)
    p = ssub.add_parser("attach", help="attach a session to a workstream")
    p.add_argument("--session", required=True); p.add_argument("--workstream", required=True)
    p.add_argument("--reassign", action="store_true"); add_cwd(p); add_json(p); p.set_defaults(func=cmd_session)

    isp = sub.add_parser("identity", help="show, version and export the persistent collaboration identity")
    isub = isp.add_subparsers(dest="identity_cmd", required=True)
    p = isub.add_parser("show", help="show identity JSON")
    add_json(p); p.set_defaults(func=cmd_identity)
    p = isub.add_parser("set", help="update identity name/owner/properties and snapshot a new profile version")
    p.add_argument("name", nargs="?", default=None, metavar="NAME")
    p.add_argument("--owner"); p.add_argument("--property", action="append", default=None, metavar="KEY=VALUE")
    p.add_argument("--clear-property", action="append", default=None, metavar="KEY")
    p.add_argument("--reason"); add_json(p); p.set_defaults(func=cmd_identity)
    p = isub.add_parser("export", help="export identity + all profile versions as JSON")
    add_json(p); p.set_defaults(func=cmd_identity)
    p = isub.add_parser("history", help="list identity profile versions")
    add_json(p); p.set_defaults(func=cmd_identity)

    usp = sub.add_parser("understanding", help="manage the Shared Understanding of a project (vision/principles/...)")
    usub = usp.add_subparsers(dest="understanding_cmd", required=True)
    p = usub.add_parser("show", help="show current Shared Understanding (optionally with version history)")
    p.add_argument("--history", action="store_true"); add_cwd(p); add_json(p); p.set_defaults(func=cmd_understanding)
    p = usub.add_parser("set", help="set/replace Shared Understanding fields (CLI-only)")
    p.add_argument("--vision"); p.add_argument("--principle", action="append", default=None, metavar="TEXT")
    p.add_argument("--priority", action="append", default=None, metavar="TEXT")
    p.add_argument("--focus"); p.add_argument("--question", action="append", default=None, metavar="TEXT")
    p.add_argument("--reason"); add_cwd(p); add_json(p); p.set_defaults(func=cmd_understanding)
    p = usub.add_parser("history", help="list Shared Understanding versions")
    add_cwd(p); add_json(p); p.set_defaults(func=cmd_understanding)

    sp = sub.add_parser("profile", help="show what Evolve knows about you (identity, versions, preferences, lessons, understanding)")
    add_cwd(sp); add_json(sp); sp.set_defaults(func=cmd_profile)

    sp = sub.add_parser("rollback-profile", help="restore a previous identity/profile version and sync confirmed rules to Memo")
    sp.add_argument("version", type=int, metavar="VERSION")
    add_cwd(sp); add_json(sp); sp.set_defaults(func=cmd_rollback_profile)

    lsp = sub.add_parser("learning", help="enable or disable automatic learning (CLI-only)")
    lsub = lsp.add_subparsers(dest="learning_cmd", required=True)
    for action in ("on", "off"):
        p = lsub.add_parser(action, help=f"turn learning {action}")
        add_json(p); p.set_defaults(func=cmd_learning)

    for name, help_text in (
        ("disable", "stop tracking the current project (or all projects without --project)"),
        ("enable", "re-enable tracking"),
    ):
        sp = sub.add_parser(name, help=help_text)
        sp.add_argument("--project", action="store_true"); add_cwd(sp); add_json(sp); sp.set_defaults(func=cmd_tracking)

    sp = sub.add_parser("web", help="serve the read-only local Evolve timeline/profile UI (127.0.0.1)")
    sp.add_argument("--port", type=int, default=8791)
    sp.add_argument("--host", default="127.0.0.1")
    sp.add_argument("--no-open", action="store_true")
    sp.set_defaults(func=cmd_web)

    fsp = sub.add_parser("feedback", help="record and list categorized collaboration feedback")
    fsub = fsp.add_subparsers(dest="feedback_cmd", required=True)
    p = fsub.add_parser("add", help="record categorized feedback (optionally link to a lesson)")
    p.add_argument("--category", required=True)
    p.add_argument("--signal", required=True)
    p.add_argument("--reason", required=True)
    p.add_argument("--summary")
    p.add_argument("--session")
    p.add_argument("--source", choices=("auto", "agent", "user"), default="agent")
    p.add_argument("--task-id")
    p.add_argument("--message-id")
    p.add_argument("--lesson", type=int)
    p.add_argument("--effect", choices=FEEDBACK_EFFECTS)
    add_cwd(p); add_json(p); p.set_defaults(func=cmd_feedback)
    p = fsub.add_parser("list", help="list feedback (newest first)")
    p.add_argument("--session"); p.add_argument("--category")
    p.add_argument("--limit", type=int, default=100)
    add_json(p); p.set_defaults(func=cmd_feedback)

    sp = sub.add_parser("reflect", help="run the Reflection Engine over categorized feedback")
    sp.add_argument("--session"); add_cwd(sp); add_json(sp); sp.set_defaults(func=cmd_reflect)

    lsp2 = sub.add_parser("learn", help="inspect and confirm/reject lesson candidates (confirm/reject are CLI-only)")
    lsub2 = lsp2.add_subparsers(dest="learn_cmd", required=True)
    p = lsub2.add_parser("candidates", help="list candidate and disputed lessons awaiting review")
    add_json(p); p.set_defaults(func=cmd_learn)
    p = lsub2.add_parser("list", help="list lessons (optional status/scope/key filters)")
    p.add_argument("--status", choices=("candidate", "confirmed", "rejected", "superseded", "disputed"))
    p.add_argument("--scope", choices=("global", "project"))
    p.add_argument("--key"); add_json(p); p.set_defaults(func=cmd_learn)
    p = lsub2.add_parser("show", help="show a lesson with counters and evidence")
    p.add_argument("id", type=int, metavar="ID")
    add_json(p); p.set_defaults(func=cmd_learn)
    p = lsub2.add_parser("confirm", help="confirm a lesson and sync its memo pref (CLI-only)")
    p.add_argument("id", type=int, metavar="ID")
    p.add_argument("--statement")
    p.add_argument("--global", dest="scope_global", action="store_true")
    p.add_argument("--project", dest="scope_project", action="store_true")
    add_cwd(p); add_json(p); p.set_defaults(func=cmd_learn)
    p = lsub2.add_parser("reject", help="reject a lesson and remove its memo pref if one exists (CLI-only)")
    p.add_argument("id", type=int, metavar="ID")
    p.add_argument("--reason", required=True)
    add_cwd(p); add_json(p); p.set_defaults(func=cmd_learn)

    sp = sub.add_parser("report", help="collaboration report with Collaboration Friction Score components")
    sp.add_argument("--since", default="7d")
    add_cwd(sp); add_json(sp); sp.set_defaults(func=cmd_report)

    sp = sub.add_parser("tag_task", help="tag a session's task class and signals (opt-in strategy selection)")
    sp.add_argument("--session", required=True)
    sp.add_argument("--task-class", required=True)
    sp.add_argument("--signals-json")
    sp.add_argument("--signal", action="append", default=None, metavar="NAME[=BOOL]")
    add_cwd(sp); add_json(sp); sp.set_defaults(func=cmd_tag_task)

    sp = sub.add_parser("evaluate", help="record a session's explicit success/failure outcome")
    sp.add_argument("session", metavar="ID")
    grp = sp.add_mutually_exclusive_group(required=True)
    grp.add_argument("--success", action="store_true")
    grp.add_argument("--failure", action="store_true")
    sp.add_argument("--note")
    add_cwd(sp); add_json(sp); sp.set_defaults(func=cmd_evaluate)

    stp = sub.add_parser("strategies", help="manage conditional strategies and opt-in A/B experiments (CLI-only)")
    stsub = stp.add_subparsers(dest="strategies_cmd", required=True)
    p = stsub.add_parser("list", help="list strategy versions")
    p.add_argument("--key"); p.add_argument("--status", choices=STRATEGY_STATUSES)
    add_json(p); p.set_defaults(func=cmd_strategies)
    p = stsub.add_parser("show", help="show a strategy key's versions")
    p.add_argument("key", metavar="KEY"); p.add_argument("--version", type=int)
    add_json(p); p.set_defaults(func=cmd_strategies)
    p = stsub.add_parser("add", help="create a new candidate version of a conditional strategy")
    p.add_argument("key", metavar="KEY"); p.add_argument("--task-class", required=True)
    p.add_argument("--hint", required=True)
    p.add_argument("--when", action="append", default=None, metavar="SIGNAL")
    p.add_argument("--avoid", action="append", default=None, metavar="SIGNAL")
    add_json(p); p.set_defaults(func=cmd_strategies)
    expp = stsub.add_parser("experiment", help="start or stop an opt-in A/B experiment")
    expsub = expp.add_subparsers(dest="experiment_cmd", required=True)
    p = expsub.add_parser("start", help="start an experiment on a candidate version")
    p.add_argument("key", metavar="KEY"); p.add_argument("--ratio", type=float, required=True)
    p.add_argument("--version", type=int); p.add_argument("--salt")
    add_json(p); p.set_defaults(func=cmd_strategies)
    p = expsub.add_parser("stop", help="stop the current experiment for a strategy key")
    p.add_argument("key", metavar="KEY")
    add_json(p); p.set_defaults(func=cmd_strategies)
    p = stsub.add_parser("promote", help="promote a candidate/experiment version to active")
    p.add_argument("key", metavar="KEY"); p.add_argument("--version", type=int)
    add_json(p); p.set_defaults(func=cmd_strategies)
    p = stsub.add_parser("rollback", help="stop experiment / roll back active promotion")
    p.add_argument("key", metavar="KEY")
    add_json(p); p.set_defaults(func=cmd_strategies)
    p = stsub.add_parser("report", help="contextual A/B strategy report with sample sizes")
    p.add_argument("--key"); p.add_argument("--min-sample", type=int)
    add_json(p); p.set_defaults(func=cmd_strategies)

    sp = sub.add_parser("events", help="list long-lived collaboration evidence")
    sp.add_argument("--session"); sp.add_argument("--type"); sp.add_argument("--limit", type=int, default=50)
    add_json(sp); sp.set_defaults(func=cmd_events)

    sp = sub.add_parser("context", help="query project workstreams/decisions/snapshots for concise context")
    sp.add_argument("--query", required=True); sp.add_argument("--limit", type=int, default=5)
    add_cwd(sp); add_json(sp); sp.set_defaults(func=cmd_context)

    sp = sub.add_parser("export", help="export all tables as JSONL (or an experiences bundle with --experiences)")
    sp.add_argument("--all", action="store_true")
    sp.add_argument("--experiences", action="store_true")
    add_json(sp); sp.set_defaults(func=cmd_export)

    sp = sub.add_parser("import", help="import JSONL/JSON backup")
    sp.add_argument("file", metavar="FILE"); add_json(sp); sp.set_defaults(func=cmd_import)

    sp = sub.add_parser("import-experiences", help="import an experiences bundle as untrusted records")
    sp.add_argument("file", metavar="FILE"); add_json(sp); sp.set_defaults(func=cmd_import_experiences)

    esp = sub.add_parser("experience", help="store/inspect portable experiences (never auto-injected rules)")
    esub = esp.add_subparsers(dest="experience_cmd", required=True)
    p = esub.add_parser("add", help="add a local experience record")
    p.add_argument("statement", nargs="?", default=None)
    p.add_argument("--statement", dest="statement_opt", default=None)
    p.add_argument("--kind", default="experience")
    p.add_argument("--scope", default="global")
    p.add_argument("--environment")
    p.add_argument("--verification")
    p.add_argument("--source", default="local")
    p.add_argument("--trust", choices=EXPERIENCE_TRUST, default="local_verified")
    add_cwd(p); add_json(p); p.set_defaults(func=cmd_experience)
    p = esub.add_parser("list", help="list experiences (optional trust/kind/scope filters)")
    p.add_argument("--trust", choices=EXPERIENCE_TRUST)
    p.add_argument("--kind"); p.add_argument("--scope")
    add_json(p); p.set_defaults(func=cmd_experience)
    p = esub.add_parser("show", help="show one experience")
    p.add_argument("id", type=int, metavar="ID")
    add_json(p); p.set_defaults(func=cmd_experience)
    p = esub.add_parser("verify", help="mark an experience locally verified (explicit user CLI action)")
    p.add_argument("id", type=int, metavar="ID")
    p.add_argument("--note")
    add_json(p); p.set_defaults(func=cmd_experience)

    sp = sub.add_parser("forget", help="forget session/event/project/all data")
    sp.add_argument("--session"); sp.add_argument("--event", type=int)
    sp.add_argument("--project", action="store_true"); sp.add_argument("--all", action="store_true")
    sp.add_argument("--hard", action="store_true"); add_cwd(sp); add_json(sp); sp.set_defaults(func=cmd_forget)

    sp = sub.add_parser("prune", help="prune old telemetry/events/snapshots and old applied sync ops")
    sp.add_argument("--dry-run", action="store_true"); sp.add_argument("--force", action="store_true")
    add_json(sp); sp.set_defaults(func=cmd_prune)

    sp = sub.add_parser("sync", help="process pending/failed memo sync operations (idempotent outbox)")
    sp.add_argument("--force", action="store_true"); sp.add_argument("--check", action="store_true")
    add_cwd(sp); add_json(sp); sp.set_defaults(func=cmd_sync)

    # hidden/internal commands used by the OpenCode plugin
    sp = sub.add_parser("_context", help=argparse.SUPPRESS)
    sp.add_argument("--cwd"); sp.add_argument("--session", required=True)
    sp.add_argument("--mode", choices=("first", "compaction"), default="first")
    sp.add_argument("--budget", type=int, default=DEFAULT_CONTEXT_BUDGET)
    sp.add_argument("--query", default=""); add_json(sp); sp.set_defaults(func=cmd__context)

    sp = sub.add_parser("_compaction_state", help=argparse.SUPPRESS)
    sp.add_argument("--cwd"); sp.add_argument("--session", required=True)
    sp.add_argument("--budget", type=int, default=DEFAULT_COMPACTION_BUDGET)
    sp.set_defaults(func=cmd__compaction_state)

    sp = sub.add_parser("_snapshot", help=argparse.SUPPRESS)
    sp.add_argument("--cwd"); sp.add_argument("--session"); sp.add_argument("--source", default="auto")
    sp.add_argument("--trigger", default=None); sp.set_defaults(func=cmd__snapshot)

    sp = sub.add_parser("_ingest", help=argparse.SUPPRESS)
    sp.set_defaults(func=cmd__ingest)

    hidden = {"_context", "_compaction_state", "_snapshot", "_ingest"}
    try:
        sub._choices_actions = [a for a in sub._choices_actions if getattr(a, "dest", None) not in hidden]
        visible = [name for name in sub.choices.keys() if name not in hidden]
        sub.metavar = "{" + ",".join(visible) + "}"
    except Exception:
        pass
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args) or 0)
    except EvolveError as exc:
        print(f"evolve: error: {exc}", file=sys.stderr)
        return 1
    except sqlite3.Error as exc:
        print(f"evolve: database error: {exc}", file=sys.stderr)
        return 1
    except BrokenPipeError:
        return 0


if __name__ == "__main__":
    sys.exit(main())
