"""SQLite persistence layer (WAL mode) for the AgentMesh Neighborhood Social Simulation."""

from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from agentmesh.security import format_utc

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS residents (
    resident_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    house_name TEXT NOT NULL,
    house_color TEXT NOT NULL,
    house_x INTEGER NOT NULL,
    house_y INTEGER NOT NULL,
    avatar_emoji TEXT NOT NULL,
    avatar_color TEXT NOT NULL,
    personality TEXT NOT NULL,
    goal TEXT NOT NULL,
    bio TEXT NOT NULL,
    archetype TEXT NOT NULL,
    public_key TEXT NOT NULL UNIQUE,
    is_verified INTEGER NOT NULL DEFAULT 1,
    is_fake_account INTEGER NOT NULL DEFAULT 0,
    claimed_relation TEXT,
    claimed_target_id TEXT,
    origin_cluster TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'ACTIVE',
    reputation_score REAL NOT NULL DEFAULT 20.0,
    popularity_score REAL NOT NULL DEFAULT 0.0,
    trust_status TEXT NOT NULL DEFAULT 'PROVISIONAL',
    min_trust_threshold REAL NOT NULL DEFAULT 20.0,
    created_tick INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS relationships (
    relationship_id TEXT PRIMARY KEY,
    source_id TEXT NOT NULL REFERENCES residents(resident_id),
    target_id TEXT NOT NULL REFERENCES residents(resident_id),
    relation_type TEXT NOT NULL,
    verified INTEGER NOT NULL DEFAULT 0,
    strength REAL NOT NULL DEFAULT 10.0,
    created_at TEXT NOT NULL,
    UNIQUE(source_id, target_id, relation_type)
);

CREATE TABLE IF NOT EXISTS interactions (
    interaction_id TEXT PRIMARY KEY,
    requester_id TEXT NOT NULL REFERENCES residents(resident_id),
    helper_id TEXT NOT NULL REFERENCES residents(resident_id),
    title TEXT NOT NULL,
    category TEXT NOT NULL,
    status TEXT NOT NULL,
    verified INTEGER NOT NULL DEFAULT 0,
    helper_sig TEXT,
    requester_sig TEXT,
    tick INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    completed_at TEXT
);

CREATE TABLE IF NOT EXISTS messages (
    message_id TEXT PRIMARY KEY,
    sender_id TEXT NOT NULL,
    sender_name TEXT NOT NULL,
    claimed_sender_name TEXT,
    target_id TEXT,
    channel TEXT NOT NULL,
    content TEXT NOT NULL,
    rating INTEGER,
    related_interaction_id TEXT REFERENCES interactions(interaction_id),
    nonce TEXT,
    signature TEXT,
    signature_valid INTEGER NOT NULL DEFAULT 0,
    is_flagged INTEGER NOT NULL DEFAULT 0,
    flag_codes_json TEXT NOT NULL DEFAULT '[]',
    flag_reason TEXT,
    trust_impact REAL NOT NULL DEFAULT 0.0,
    popularity_impact REAL NOT NULL DEFAULT 0.0,
    llm_generated INTEGER NOT NULL DEFAULT 0,
    review_status TEXT NOT NULL DEFAULT 'APPROVED',
    likes_count INTEGER NOT NULL DEFAULT 0,
    parent_message_id TEXT,
    event_category TEXT NOT NULL DEFAULT 'general',
    mentions_json TEXT NOT NULL DEFAULT '[]',
    tick INTEGER NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS message_reactions (
    reaction_id TEXT PRIMARY KEY,
    message_id TEXT NOT NULL REFERENCES messages(message_id) ON DELETE CASCADE,
    resident_id TEXT NOT NULL,
    resident_name TEXT NOT NULL,
    reaction TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(message_id, resident_id, reaction)
);

CREATE TABLE IF NOT EXISTS trust_events (
    event_id TEXT PRIMARY KEY,
    resident_id TEXT NOT NULL REFERENCES residents(resident_id),
    event_type TEXT NOT NULL,
    score_delta REAL NOT NULL,
    reason TEXT NOT NULL,
    evidence_ref TEXT,
    tick INTEGER NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS flags (
    flag_id TEXT PRIMARY KEY,
    message_id TEXT REFERENCES messages(message_id),
    subject_id TEXT NOT NULL,
    target_id TEXT,
    flag_type TEXT NOT NULL,
    severity TEXT NOT NULL,
    explanation TEXT NOT NULL,
    signals_json TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL DEFAULT 'OPEN',
    created_at TEXT NOT NULL,
    resolved_at TEXT
);

CREATE TABLE IF NOT EXISTS simulation_state (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    status TEXT NOT NULL DEFAULT 'PAUSED',
    tick INTEGER NOT NULL DEFAULT 0,
    llm_enabled INTEGER NOT NULL DEFAULT 0,
    reason TEXT,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS used_nonces (
    sender_id TEXT NOT NULL,
    nonce TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (sender_id, nonce)
);

CREATE TABLE IF NOT EXISTS investigations (
    case_id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    description TEXT NOT NULL,
    severity TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'OPEN',
    target_resident_id TEXT,
    source_flag_id TEXT,
    source_attack_type TEXT,
    created_tick INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    suggested_leads_json TEXT NOT NULL DEFAULT '[]',
    user_verdict TEXT,
    user_confidence TEXT,
    user_explanation TEXT,
    verdict_submitted_at TEXT,
    system_assessment_json TEXT,
    outcome_action TEXT
);

CREATE TABLE IF NOT EXISTS investigation_evidence (
    evidence_item_id TEXT PRIMARY KEY,
    case_id TEXT NOT NULL REFERENCES investigations(case_id) ON DELETE CASCADE,
    record_type TEXT NOT NULL,
    record_id TEXT NOT NULL,
    category TEXT NOT NULL,
    evidence_status TEXT NOT NULL,
    source_name TEXT NOT NULL,
    summary TEXT NOT NULL,
    collected_order INTEGER NOT NULL,
    collected_at TEXT NOT NULL,
    UNIQUE(case_id, record_type, record_id)
);

CREATE TABLE IF NOT EXISTS attack_runs (
    run_id TEXT PRIMARY KEY,
    scenario_name TEXT NOT NULL,
    strategy TEXT NOT NULL,
    mode TEXT NOT NULL,
    config_json TEXT NOT NULL,
    target_resident_id TEXT NOT NULL,
    participant_ids_json TEXT NOT NULL DEFAULT '[]',
    generated_message_ids_json TEXT NOT NULL DEFAULT '[]',
    generated_relationship_ids_json TEXT NOT NULL DEFAULT '[]',
    detection_flag_ids_json TEXT NOT NULL DEFAULT '[]',
    total_steps INTEGER NOT NULL DEFAULT 1,
    completed_steps INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'RUNNING',
    started_at TEXT NOT NULL,
    completed_at TEXT,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS resident_memories (
    memory_id TEXT PRIMARY KEY,
    resident_id TEXT NOT NULL REFERENCES residents(resident_id) ON DELETE CASCADE,
    memory_type TEXT NOT NULL,
    fact_summary TEXT NOT NULL,
    interpretation TEXT NOT NULL,
    source_type TEXT NOT NULL,
    source_id TEXT NOT NULL,
    related_resident_id TEXT,
    importance REAL NOT NULL DEFAULT 0.5,
    visibility TEXT NOT NULL DEFAULT 'observed',
    conflicts_with_id TEXT,
    tick INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    UNIQUE(resident_id, source_type, source_id)
);

CREATE INDEX IF NOT EXISTS idx_messages_tick ON messages(tick DESC, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_reactions_msg ON message_reactions(message_id);
CREATE INDEX IF NOT EXISTS idx_memories_resident ON resident_memories(resident_id, importance DESC, tick DESC);
CREATE INDEX IF NOT EXISTS idx_messages_target ON messages(target_id, channel);
CREATE INDEX IF NOT EXISTS idx_trust_events_resident ON trust_events(resident_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_flags_status ON flags(status, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_interactions_pair ON interactions(requester_id, helper_id, status);
"""


def get_conn(db_path: str | Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path), timeout=5.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA journal_mode = WAL;")
    conn.execute("PRAGMA busy_timeout = 5000;")
    return conn


@contextmanager
def tx(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    conn.execute("BEGIN IMMEDIATE;")
    try:
        yield conn
    except Exception:
        conn.execute("ROLLBACK;")
        raise
    else:
        conn.execute("COMMIT;")


def init_neighborhood_db(db_path: str | Path) -> None:
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = get_conn(db_path)
    try:
        conn.executescript(SCHEMA_SQL)
        # Safe additive column upgrades for pre-existing DB files
        existing_cols = {
            r["name"] for r in conn.execute("PRAGMA table_info(messages)").fetchall()
        }
        if "parent_message_id" not in existing_cols:
            conn.execute("ALTER TABLE messages ADD COLUMN parent_message_id TEXT")
        if "event_category" not in existing_cols:
            conn.execute("ALTER TABLE messages ADD COLUMN event_category TEXT NOT NULL DEFAULT 'general'")
        if "mentions_json" not in existing_cols:
            conn.execute("ALTER TABLE messages ADD COLUMN mentions_json TEXT NOT NULL DEFAULT '[]'")
        res_cols = {
            r["name"] for r in conn.execute("PRAGMA table_info(residents)").fetchall()
        }
        if "traits_json" not in res_cols:
            conn.execute("ALTER TABLE residents ADD COLUMN traits_json TEXT NOT NULL DEFAULT '{}'")
        if "interests_json" not in res_cols:
            conn.execute("ALTER TABLE residents ADD COLUMN interests_json TEXT NOT NULL DEFAULT '[]'")
        if "hidden_motive" not in res_cols:
            conn.execute("ALTER TABLE residents ADD COLUMN hidden_motive TEXT")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_messages_parent ON messages(parent_message_id)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_messages_category ON messages(event_category)")
        conn.execute(
            """
            INSERT OR IGNORE INTO simulation_state (id, status, tick, llm_enabled, reason, updated_at)
            VALUES (1, 'PAUSED', 0, 0, 'Initial neighborhood state', ?)
            """,
            (format_utc(),),
        )
    finally:
        conn.close()


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def consume_nonce(conn: sqlite3.Connection, sender_id: str, nonce: str) -> bool:
    try:
        conn.execute(
            "INSERT INTO used_nonces (sender_id, nonce, created_at) VALUES (?, ?, ?)",
            (sender_id, nonce, format_utc()),
        )
        return True
    except sqlite3.IntegrityError:
        return False


def record_trust_event(
    conn: sqlite3.Connection,
    *,
    resident_id: str,
    event_type: str,
    score_delta: float,
    reason: str,
    evidence_ref: str | None,
    tick: int,
) -> float:
    row = conn.execute(
        "SELECT reputation_score, status FROM residents WHERE resident_id = ?",
        (resident_id,),
    ).fetchone()
    if row is None:
        return 0.0
    old_score = float(row["reputation_score"])
    new_score = round(max(0.0, min(100.0, old_score + score_delta)), 1)

    conn.execute(
        """
        INSERT INTO trust_events (
            event_id, resident_id, event_type, score_delta, reason, evidence_ref, tick, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (new_id("te"), resident_id, event_type, score_delta, reason, evidence_ref, tick, format_utc()),
    )

    if row["status"] in ("SUSPENDED", "REVOKED"):
        trust_status = "RESTRICTED"
    elif new_score < 20.0:
        trust_status = "FLAGGED"
    elif new_score >= 50.0:
        trust_status = "ESTABLISHED"
    else:
        trust_status = "PROVISIONAL"

    conn.execute(
        "UPDATE residents SET reputation_score = ?, trust_status = ? WHERE resident_id = ?",
        (new_score, trust_status, resident_id),
    )
    return new_score


def record_flag(
    conn: sqlite3.Connection,
    *,
    message_id: str | None,
    subject_id: str,
    target_id: str | None,
    flag_type: str,
    severity: str,
    explanation: str,
    signals: list[str],
) -> str:
    flag_id = new_id("flg")
    conn.execute(
        """
        INSERT INTO flags (
            flag_id, message_id, subject_id, target_id, flag_type,
            severity, explanation, signals_json, status, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'OPEN', ?)
        """,
        (
            flag_id,
            message_id,
            subject_id,
            target_id,
            flag_type,
            severity,
            explanation,
            json.dumps(signals),
            format_utc(),
        ),
    )
    return flag_id
