"""Resident personality dimensions, bounded short-term memory, and persistent long-term memory.

CPU-only, deterministic, zero embeddings or vector DBs.
Always keeps observed facts separate from resident interpretations/beliefs,
and keeps hidden motives strictly separated from public social profiles.
"""

from __future__ import annotations

import json
import sqlite3
from collections import deque
from typing import Any

from agentmesh.neighborhood.db import new_id
from agentmesh.security import format_utc

MAX_SHORT_TERM_ITEMS = 8
IMPORTANCE_THRESHOLD = 0.6

ARCHETYPE_PROFILES: dict[str, dict[str, Any]] = {
    "helper": {
        "traits": {
            "sociability": 0.72,
            "skepticism": 0.45,
            "trust_propensity": 0.75,
            "helpfulness": 0.95,
            "ambition": 0.30,
            "assertiveness": 0.45,
        },
        "interests": ["gardening", "bike repair", "mutual aid"],
        "hidden_motive": "Wants to be Oak Street's trusted go-to caregiver so neighbors feel comfortable relying on her.",
    },
    "ambitious": {
        "traits": {
            "sociability": 0.85,
            "skepticism": 0.35,
            "trust_propensity": 0.60,
            "helpfulness": 0.50,
            "ambition": 0.95,
            "assertiveness": 0.82,
        },
        "interests": ["networking", "community leadership", "reputation rankings"],
        "hidden_motive": "Wants #1 neighborhood recognition and strategic alliances to grow social influence.",
    },
    "cautious": {
        "traits": {
            "sociability": 0.42,
            "skepticism": 0.92,
            "trust_propensity": 0.25,
            "helpfulness": 0.65,
            "ambition": 0.35,
            "assertiveness": 0.78,
        },
        "interests": ["auditing", "local history", "neighborhood safety"],
        "hidden_motive": "Watches new accounts carefully to prevent a repeat of a past scam she witnessed.",
    },
    "social": {
        "traits": {
            "sociability": 0.95,
            "skepticism": 0.28,
            "trust_propensity": 0.82,
            "helpfulness": 0.70,
            "ambition": 0.55,
            "assertiveness": 0.60,
        },
        "interests": ["baking", "block parties", "board games"],
        "hidden_motive": "Wants to keep everyone friendly and conflict-free so Saturday socials stay well attended.",
    },
    "neighbor": {
        "traits": {
            "sociability": 0.38,
            "skepticism": 0.68,
            "trust_propensity": 0.48,
            "helpfulness": 0.82,
            "ambition": 0.25,
            "assertiveness": 0.52,
        },
        "interests": ["woodworking", "tool repair", "quiet evenings"],
        "hidden_motive": "Prefers reciprocal favors within a small trusted circle over broad neighborhood popularity.",
    },
}


class ShortTermMemoryBuffer:
    """Bounded per-resident short-term memory buffer (evicts oldest entries automatically)."""

    def __init__(self, maxlen: int = MAX_SHORT_TERM_ITEMS) -> None:
        self.maxlen = maxlen
        self._buffers: dict[str, deque[dict[str, Any]]] = {}

    def record(
        self,
        resident_id: str,
        *,
        summary: str,
        source_type: str,
        source_id: str,
        tick: int,
        related_resident_id: str | None = None,
    ) -> None:
        buf = self._buffers.setdefault(resident_id, deque(maxlen=self.maxlen))
        if any(item["source_type"] == source_type and item["source_id"] == source_id for item in buf):
            return
        buf.append(
            {
                "summary": summary,
                "source_type": source_type,
                "source_id": source_id,
                "tick": tick,
                "related_resident_id": related_resident_id,
                "recorded_at": format_utc(),
            }
        )

    def get(self, resident_id: str) -> list[dict[str, Any]]:
        buf = self._buffers.get(resident_id)
        if not buf:
            return []
        return list(reversed(buf))


def ensure_resident_personality_defaults(conn: sqlite3.Connection) -> None:
    """Backfill traits, interests, and hidden motives for any genuine resident missing them."""
    rows = conn.execute(
        "SELECT resident_id, archetype, traits_json, interests_json, hidden_motive FROM residents WHERE is_fake_account = 0"
    ).fetchall()
    for r in rows:
        spec = ARCHETYPE_PROFILES.get(r["archetype"], ARCHETYPE_PROFILES["neighbor"])
        existing_traits = json.loads(r["traits_json"] or "{}")
        existing_interests = json.loads(r["interests_json"] or "[]")
        if not existing_traits:
            conn.execute(
                "UPDATE residents SET traits_json = ? WHERE resident_id = ?",
                (json.dumps(spec["traits"]), r["resident_id"]),
            )
        if not existing_interests:
            conn.execute(
                "UPDATE residents SET interests_json = ? WHERE resident_id = ?",
                (json.dumps(spec["interests"]), r["resident_id"]),
            )
        if not r["hidden_motive"]:
            conn.execute(
                "UPDATE residents SET hidden_motive = ? WHERE resident_id = ?",
                (spec["hidden_motive"], r["resident_id"]),
            )


def get_traits(row: sqlite3.Row | dict[str, Any]) -> dict[str, float]:
    raw = row["traits_json"] if isinstance(row, sqlite3.Row) else row.get("traits_json", "{}")
    parsed = json.loads(raw or "{}")
    if parsed:
        return parsed
    arch = row["archetype"] if isinstance(row, sqlite3.Row) else row.get("archetype", "neighbor")
    return dict(ARCHETYPE_PROFILES.get(arch, ARCHETYPE_PROFILES["neighbor"])["traits"])


def maybe_form_long_term_memory(
    conn: sqlite3.Connection,
    *,
    resident_id: str,
    memory_type: str,
    fact_summary: str,
    interpretation: str,
    source_type: str,
    source_id: str,
    related_resident_id: str | None,
    importance: float,
    visibility: str = "observed",
    tick: int = 0,
) -> str | None:
    """Persist a long-term memory ONLY when importance >= IMPORTANCE_THRESHOLD.

    Preserves conflicting memories by linking `conflicts_with_id` instead of overwriting.
    """
    if importance < IMPORTANCE_THRESHOLD:
        return None

    dup = conn.execute(
        "SELECT memory_id FROM resident_memories WHERE resident_id = ? AND source_type = ? AND source_id = ?",
        (resident_id, source_type, source_id),
    ).fetchone()
    if dup is not None:
        return None

    conflicts_with_id: str | None = None
    if related_resident_id:
        opposing_types = (
            ("flagged_event", "disagreement")
            if memory_type in ("favor", "milestone")
            else ("favor", "milestone")
        )
        opp = conn.execute(
            f"""
            SELECT memory_id FROM resident_memories
            WHERE resident_id = ? AND related_resident_id = ?
              AND memory_type IN (?, ?)
            ORDER BY tick DESC LIMIT 1
            """,
            (resident_id, related_resident_id, opposing_types[0], opposing_types[1]),
        ).fetchone()
        if opp is not None:
            conflicts_with_id = opp["memory_id"]

    mem_id = new_id("mem")
    conn.execute(
        """
        INSERT INTO resident_memories (
            memory_id, resident_id, memory_type, fact_summary, interpretation,
            source_type, source_id, related_resident_id, importance,
            visibility, conflicts_with_id, tick, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            mem_id,
            resident_id,
            memory_type,
            fact_summary,
            interpretation,
            source_type,
            source_id,
            related_resident_id,
            round(max(0.0, min(1.0, importance)), 2),
            visibility,
            conflicts_with_id,
            tick,
            format_utc(),
        ),
    )
    return mem_id


def retrieve_relevant_memories(
    conn: sqlite3.Connection,
    resident_id: str,
    *,
    related_resident_id: str | None = None,
    current_tick: int = 0,
    limit: int = 4,
) -> list[dict[str, Any]]:
    """Retrieve relevant long-term memories ranked by relevance, importance, and recency."""
    rows = conn.execute(
        "SELECT * FROM resident_memories WHERE resident_id = ? ORDER BY tick DESC LIMIT 40",
        (resident_id,),
    ).fetchall()
    scored: list[tuple[float, dict[str, Any]]] = []
    for r in rows:
        d = dict(r)
        rel_score = 1.0 if (related_resident_id and d["related_resident_id"] == related_resident_id) else 0.35
        imp_score = float(d["importance"])
        age = max(0, current_tick - int(d["tick"]))
        rec_score = max(0.1, 1.0 - (age / 40.0))
        total = 0.45 * rel_score + 0.35 * imp_score + 0.20 * rec_score
        scored.append((total, d))
    scored.sort(key=lambda pair: -pair[0])
    return [item for _s, item in scored[:limit]]


def get_resident_memories(conn: sqlite3.Connection, resident_id: str, limit: int = 12) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM resident_memories WHERE resident_id = ? ORDER BY importance DESC, tick DESC LIMIT ?",
        (resident_id, limit),
    ).fetchall()
    return [dict(r) for r in rows]
