"""SQLite persistence layer (WAL mode, foreign keys, atomic state transitions)."""

from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from agentmesh.models import NetworkState
from agentmesh.security import format_utc

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS agents (
    agent_id TEXT PRIMARY KEY,
    display_name TEXT NOT NULL,
    public_key TEXT NOT NULL UNIQUE,
    owner_label TEXT,
    capabilities_json TEXT NOT NULL,
    permissions_json TEXT NOT NULL,
    status TEXT NOT NULL,
    availability TEXT NOT NULL,
    reputation_score REAL NOT NULL,
    trust_status TEXT NOT NULL,
    created_at TEXT NOT NULL,
    last_seen_at TEXT
);

CREATE TABLE IF NOT EXISTS tasks (
    task_id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    description TEXT NOT NULL,
    state TEXT NOT NULL,
    created_by TEXT NOT NULL,
    lead_agent_id TEXT REFERENCES agents(agent_id),
    dataset_ref TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    human_decision TEXT,
    human_decision_reason TEXT
);

CREATE TABLE IF NOT EXISTS contracts (
    contract_id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL REFERENCES tasks(task_id),
    requester_id TEXT NOT NULL REFERENCES agents(agent_id),
    recipient_id TEXT NOT NULL REFERENCES agents(agent_id),
    role TEXT NOT NULL,
    required_capability TEXT NOT NULL,
    artifact_type TEXT NOT NULL,
    scope_json TEXT NOT NULL,
    status TEXT NOT NULL,
    expires_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS messages (
    message_id TEXT PRIMARY KEY,
    sender_id TEXT NOT NULL REFERENCES agents(agent_id),
    recipient_id TEXT REFERENCES agents(agent_id),
    task_id TEXT REFERENCES tasks(task_id),
    contract_id TEXT REFERENCES contracts(contract_id),
    message_type TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    timestamp TEXT NOT NULL,
    nonce TEXT NOT NULL,
    signature TEXT NOT NULL,
    status TEXT NOT NULL,
    delivered_at TEXT,
    acked_at TEXT,
    review_target_id TEXT REFERENCES agents(agent_id),
    created_at TEXT NOT NULL,
    UNIQUE(sender_id, nonce)
);

CREATE TABLE IF NOT EXISTS used_nonces (
    sender_id TEXT NOT NULL,
    nonce TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (sender_id, nonce)
);

CREATE TABLE IF NOT EXISTS trust_events (
    trust_event_id TEXT PRIMARY KEY,
    agent_id TEXT NOT NULL REFERENCES agents(agent_id),
    task_id TEXT REFERENCES tasks(task_id),
    contract_id TEXT REFERENCES contracts(contract_id),
    event_type TEXT NOT NULL,
    score_delta REAL NOT NULL,
    reason TEXT NOT NULL,
    evidence_ref TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_events (
    audit_event_id TEXT PRIMARY KEY,
    actor_id TEXT,
    event_type TEXT NOT NULL,
    task_id TEXT,
    contract_id TEXT,
    message_id TEXT,
    outcome TEXT NOT NULL,
    details_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS network_state (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    state TEXT NOT NULL,
    reason TEXT,
    updated_by TEXT,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS registration_challenges (
    challenge_id TEXT PRIMARY KEY,
    public_key_fingerprint TEXT NOT NULL,
    challenge_value TEXT NOT NULL,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    consumed_at TEXT,
    status TEXT NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_peer_review_once
ON messages(sender_id, review_target_id, contract_id)
WHERE message_type = 'PEER_REVIEW';

CREATE INDEX IF NOT EXISTS idx_messages_recipient_status ON messages(recipient_id, status);
CREATE INDEX IF NOT EXISTS idx_messages_task_type ON messages(task_id, message_type);
CREATE INDEX IF NOT EXISTS idx_messages_contract_type ON messages(contract_id, message_type);
CREATE INDEX IF NOT EXISTS idx_contracts_task_status ON contracts(task_id, status);
CREATE INDEX IF NOT EXISTS idx_trust_events_agent_created ON trust_events(agent_id, created_at);
"""


def get_connection(db_path: str | Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path), timeout=5.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA journal_mode = WAL;")
    conn.execute("PRAGMA busy_timeout = 5000;")
    return conn


@contextmanager
def transaction(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    conn.execute("BEGIN IMMEDIATE;")
    try:
        yield conn
    except Exception:
        conn.execute("ROLLBACK;")
        raise
    else:
        conn.execute("COMMIT;")


def init_db(db_path: str | Path) -> None:
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = get_connection(db_path)
    try:
        conn.executescript(SCHEMA_SQL)
        now = format_utc()
        conn.execute(
            """
            INSERT OR IGNORE INTO network_state (id, state, reason, updated_by, updated_at)
            VALUES (1, ?, 'Initial state', 'system', ?)
            """,
            (NetworkState.NORMAL.value, now),
        )
    finally:
        conn.close()


def write_audit_event(
    conn: sqlite3.Connection,
    *,
    actor_id: str | None,
    event_type: str,
    outcome: str,
    task_id: str | None = None,
    contract_id: str | None = None,
    message_id: str | None = None,
    details: dict[str, Any] | None = None,
) -> str:
    audit_id = f"aud_{uuid.uuid4().hex[:16]}"
    conn.execute(
        """
        INSERT INTO audit_events (
            audit_event_id, actor_id, event_type, task_id, contract_id,
            message_id, outcome, details_json, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            audit_id,
            actor_id,
            event_type,
            task_id,
            contract_id,
            message_id,
            outcome,
            json.dumps(details or {}, sort_keys=True),
            format_utc(),
        ),
    )
    return audit_id


def consume_nonce(conn: sqlite3.Connection, sender_id: str, nonce: str) -> bool:
    """Atomically record (sender_id, nonce); return False if already used."""
    try:
        conn.execute(
            "INSERT INTO used_nonces (sender_id, nonce, created_at) VALUES (?, ?, ?)",
            (sender_id, nonce, format_utc()),
        )
        return True
    except sqlite3.IntegrityError:
        return False
