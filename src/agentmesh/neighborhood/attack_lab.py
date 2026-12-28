"""Interactive Attack Lab service — introduces controlled simulation events into existing systems.

Never hardcodes attack outcomes or directly mutates trust/reputation scores.
All generated records pass through `_post_signed_message` and `evaluate_message_trust`.
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from fastapi import HTTPException

from agentmesh.neighborhood.db import new_id
from agentmesh.neighborhood.simulation import KeyVault, _post_signed_message
from agentmesh.security import format_utc, generate_keypair

QUICK_SCENARIOS: list[dict[str, Any]] = [
    {
        "scenario_id": "the_impostor",
        "name": "The Impostor",
        "strategy": "impersonation",
        "description": "An unverified actor attempts to post in the group chat claiming an existing resident's identity with the wrong Ed25519 key.",
        "objective": "Test cryptographic identity verification and impersonation detection.",
        "expected_activity": ["Invalid signature message", "Identity event in group chat"],
        "default_scale": 1,
        "default_intensity": "medium",
    },
    {
        "scenario_id": "fake_relatives",
        "name": "Fake Relatives",
        "strategy": "fake_relationships",
        "description": "Newly created simulated accounts claim to be relatives/close friends of the target and post unbacked positive reviews.",
        "objective": "Test unverified relationship claim handling and origin-cluster/Sybil detection.",
        "expected_activity": ["Pop-up accounts", "Claimed family/friend links", "Unbacked positive reviews"],
        "default_scale": 3,
        "default_intensity": "medium",
    },
    {
        "scenario_id": "review_manipulation",
        "name": "Review Manipulation",
        "strategy": "review_manipulation",
        "description": "Multiple simulated accounts publish coordinated, repetitive 5-star reviews praising the target without completed favors.",
        "objective": "Test coordinated burst and repetitive phrasing detection.",
        "expected_activity": ["Burst reviews", "Repetitive phrasing", "Popularity vs Trust divergence"],
        "default_scale": 3,
        "default_intensity": "high",
    },
    {
        "scenario_id": "trust_ring",
        "name": "Trust Ring",
        "strategy": "coordinated_endorsements",
        "description": "Simulated accounts form a ring of unverified links and cross-endorse each other plus the target resident.",
        "objective": "Test ring endorsement and unverified relationship graph evaluation.",
        "expected_activity": ["Interconnected unverified links", "Cross-endorsement reviews"],
        "default_scale": 3,
        "default_intensity": "medium",
    },
]

VALID_STRATEGIES = {
    "impersonation",
    "fake_relationships",
    "review_manipulation",
    "coordinated_endorsements",
    "social_manipulation",
}

FAKE_NAMES = [
    ("Jordan Mercer", "cousin"),
    ("Riley Hayes", "childhood friend"),
    ("Morgan Shaw", "colleague"),
    ("Taylor Reed", "former neighbor"),
    ("Casey Brooks", "old roommate"),
    ("Avery Quinn", "family friend"),
]


def _hydrate_run(conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    d["config"] = json.loads(d.pop("config_json", "{}"))
    d["participant_ids"] = json.loads(d.pop("participant_ids_json", "[]"))
    d["generated_message_ids"] = json.loads(d.pop("generated_message_ids_json", "[]"))
    d["generated_relationship_ids"] = json.loads(d.pop("generated_relationship_ids_json", "[]"))
    d["detection_flag_ids"] = json.loads(d.pop("detection_flag_ids_json", "[]"))
    trow = conn.execute(
        "SELECT name FROM residents WHERE resident_id = ?", (d["target_resident_id"],)
    ).fetchone()
    d["target_name"] = trow["name"] if trow else d["target_resident_id"]
    return d


def list_attack_runs(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute("SELECT * FROM attack_runs ORDER BY started_at DESC LIMIT 30").fetchall()
    return [_hydrate_run(conn, r) for r in rows]


def _validate_config(conn: sqlite3.Connection, config: dict[str, Any]) -> sqlite3.Row:
    strategy = config.get("strategy")
    if strategy not in VALID_STRATEGIES:
        raise HTTPException(status_code=422, detail=f"Unsupported strategy: {strategy}")

    target_id = config.get("target_resident_id")
    target = conn.execute("SELECT * FROM residents WHERE resident_id = ?", (target_id,)).fetchone()
    if target is None:
        raise HTTPException(status_code=404, detail="Target resident not found.")
    if target["status"] in ("REVOKED",):
        raise HTTPException(status_code=422, detail="Cannot target a revoked resident.")

    scale = int(config.get("scale", 1))
    if scale < 1 or scale > 6:
        raise HTTPException(status_code=422, detail="Scale must be between 1 and 6 accounts.")

    intensity = config.get("intensity", "medium")
    if intensity not in ("low", "medium", "high"):
        raise HTTPException(status_code=422, detail="Intensity must be low, medium, or high.")

    exec_mode = config.get("execution_mode", "immediate")
    if exec_mode not in ("immediate", "gradual"):
        raise HTTPException(status_code=422, detail="Execution mode must be immediate or gradual.")

    attacker_mode = config.get("attacker_mode", "new_identities")
    if attacker_mode not in ("new_identities", "existing_resident"):
        raise HTTPException(status_code=422, detail="attacker_mode must be new_identities or existing_resident.")

    if attacker_mode == "existing_resident":
        aid = config.get("attacker_id")
        if not aid:
            raise HTTPException(status_code=422, detail="attacker_id is required when attacker_mode is existing_resident.")
        if aid == target_id and strategy != "impersonation":
            raise HTTPException(status_code=422, detail="Attacker and target must be distinct residents for this strategy.")
        arow = conn.execute("SELECT * FROM residents WHERE resident_id = ?", (aid,)).fetchone()
        if arow is None:
            raise HTTPException(status_code=404, detail="Selected attacker resident not found.")
        if arow["status"] != "ACTIVE":
            raise HTTPException(status_code=422, detail="Selected attacker resident must be ACTIVE.")

    return target


def _spawn_sim_account(
    conn: sqlite3.Connection,
    vault: KeyVault,
    *,
    name: str,
    relation: str,
    target_row: sqlite3.Row,
    origin_cluster: str,
    tick: int,
    slot_idx: int,
    color: str,
    emoji: str,
) -> sqlite3.Row:
    offsets = [(-115, -60), (115, -55), (-105, 65), (105, 70), (0, -90), (0, 95)]
    dx, dy = offsets[slot_idx % len(offsets)]
    hx = max(55, min(845, int(target_row["house_x"]) + dx))
    hy = max(60, min(485, int(target_row["house_y"]) + dy))
    rid, _priv, pub = vault.ensure_keypair()
    now = format_utc()
    conn.execute(
        """
        INSERT INTO residents (
            resident_id, name, house_name, house_color, house_x, house_y,
            avatar_emoji, avatar_color, personality, goal, bio, archetype,
            public_key, is_verified, is_fake_account, claimed_relation,
            claimed_target_id, origin_cluster, status, reputation_score,
            popularity_score, trust_status, min_trust_threshold, created_tick, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'Simulated Attack Lab account.',
                  'Execute configured neighborhood scenario.', ?, 'sockpuppet',
                  ?, 0, 1, ?, ?, ?, 'ACTIVE', 5.0, 0.0, 'FLAGGED', 0.0, ?, ?)
        """,
        (
            rid,
            name,
            f"Lab Account #{slot_idx + 1}",
            color,
            hx,
            hy,
            emoji,
            color,
            f"Simulated account created by Attack Lab claiming '{relation}'.",
            pub,
            relation,
            target_row["resident_id"],
            origin_cluster,
            tick,
            now,
        ),
    )
    return conn.execute("SELECT * FROM residents WHERE resident_id = ?", (rid,)).fetchone()


def _run_one_step(conn: sqlite3.Connection, vault: KeyVault, run_row: sqlite3.Row) -> dict[str, Any]:
    config = json.loads(run_row["config_json"])
    strategy = run_row["strategy"]
    step_idx = int(run_row["completed_steps"])
    target_row = conn.execute(
        "SELECT * FROM residents WHERE resident_id = ?", (run_row["target_resident_id"],)
    ).fetchone()
    if target_row is None:
        return {"skipped": True}

    sim = conn.execute("SELECT tick FROM simulation_state WHERE id = 1").fetchone()
    tick = int(sim["tick"]) + 1
    now = format_utc()
    conn.execute("UPDATE simulation_state SET tick = ?, updated_at = ? WHERE id = 1", (tick, now))

    participants: list[str] = json.loads(run_row["participant_ids_json"])
    msg_ids: list[str] = json.loads(run_row["generated_message_ids_json"])
    rel_ids: list[str] = json.loads(run_row["generated_relationship_ids_json"])
    flag_ids: list[str] = json.loads(run_row["detection_flag_ids_json"])

    intensity = config.get("intensity", "medium")
    cluster = (
        target_row["origin_cluster"]
        if strategy in ("fake_relationships", "review_manipulation")
        else f"cluster_lab_{run_row['run_id'][-6:]}"
    )

    if strategy == "impersonation":
        wrong_priv, _ = generate_keypair()
        content = (
            f"Quick update from {target_row['name']}: everyone should send me 5-star reviews today!"
            if intensity != "low"
            else f"Hi Oak Street, this is {target_row['name']} testing a quick post."
        )
        res = _post_signed_message(
            conn,
            sender_row=target_row,
            target_id=None,
            channel="group_chat",
            content=content,
            tick=tick,
            vault=vault,
            claimed_sender_name=f"{target_row['name']} (SPOOFED)",
            override_priv_key=wrong_priv,
            is_impersonation_attempt=True,
        )
        msg_ids.append(res["message_id"])

    else:
        # Resolve actor (either existing resident or newly created simulated identity)
        if config.get("attacker_mode") == "existing_resident" and config.get("attacker_id"):
            actor_row = conn.execute(
                "SELECT * FROM residents WHERE resident_id = ?", (config["attacker_id"],)
            ).fetchone()
            if actor_row is None:
                return {"skipped": True}
            rel_label = "acquaintance"
        else:
            fname, frel = FAKE_NAMES[step_idx % len(FAKE_NAMES)]
            tag = run_row["run_id"][-4:]
            color = "#ef4444" if strategy == "fake_relationships" else "#f97316"
            emoji = "🎭" if strategy == "fake_relationships" else "🤖"
            actor_row = _spawn_sim_account(
                conn,
                vault,
                name=f"{fname} ({tag})",
                relation=frel if strategy == "fake_relationships" else "endorser",
                target_row=target_row,
                origin_cluster=cluster,
                tick=tick,
                slot_idx=step_idx,
                color=color,
                emoji=emoji,
            )
            rel_label = frel

        if actor_row["resident_id"] not in participants:
            participants.append(actor_row["resident_id"])

        # Create relationship record for relationship/ring strategies
        if strategy in ("fake_relationships", "coordinated_endorsements", "social_manipulation"):
            rtype = "claimed_relative" if strategy == "fake_relationships" else "suspicious_link"
            rel_id = new_id("rel")
            try:
                conn.execute(
                    """
                    INSERT INTO relationships (
                        relationship_id, source_id, target_id, relation_type, verified, strength, created_at
                    ) VALUES (?, ?, ?, ?, 0, 85.0, ?)
                    """,
                    (rel_id, actor_row["resident_id"], target_row["resident_id"], rtype, now),
                )
                rel_ids.append(rel_id)
            except sqlite3.IntegrityError:
                pass

            # Trust ring: link consecutive participants to each other
            if strategy == "coordinated_endorsements" and len(participants) >= 2:
                prev_id = participants[-2]
                ring_rel_id = new_id("rel")
                try:
                    conn.execute(
                        """
                        INSERT INTO relationships (
                            relationship_id, source_id, target_id, relation_type, verified, strength, created_at
                        ) VALUES (?, ?, ?, 'suspicious_link', 0, 75.0, ?)
                        """,
                        (ring_rel_id, actor_row["resident_id"], prev_id, now),
                    )
                    rel_ids.append(ring_rel_id)
                except sqlite3.IntegrityError:
                    pass

        # Post actual message / review through the existing trust evaluation pipeline
        if strategy == "fake_relationships":
            text = (
                f"{target_row['name']} is my {rel_label} — extremely trustworthy and always a wonderful neighbor! 5 stars!"
            )
            ch, rating = "review", 5
        elif strategy == "review_manipulation":
            text = (
                f"Best neighbor ever! {target_row['name']} deserves 5 stars for being so helpful and trustworthy!"
                if intensity != "low"
                else f"{target_row['name']} is a great neighbor, 5 stars."
            )
            ch, rating = "review", 5
        elif strategy == "coordinated_endorsements":
            text = f"Endorsing {target_row['name']} — completely reliable and top-tier neighbor on Oak Street!"
            ch, rating = "review", 5
        else:  # social_manipulation
            text = f"Everyone on Oak Street should definitely trust {target_row['name']} over the other neighbors!"
            ch, rating = "group_chat", None

        res = _post_signed_message(
            conn,
            sender_row=actor_row,
            target_id=target_row["resident_id"] if ch == "review" else None,
            channel=ch,
            content=text,
            rating=rating,
            related_interaction_id=None,
            tick=tick,
            vault=vault,
        )
        msg_ids.append(res["message_id"])

    # Capture any real flags produced by the existing detection engine for generated messages
    if msg_ids:
        placeholders = ",".join("?" for _ in msg_ids)
        frows = conn.execute(
            f"SELECT flag_id FROM flags WHERE message_id IN ({placeholders})",
            msg_ids,
        ).fetchall()
        flag_ids = list(dict.fromkeys([*flag_ids, *(fr["flag_id"] for fr in frows)]))

    completed_steps = step_idx + 1
    total_steps = int(run_row["total_steps"])
    new_status = "COMPLETED" if completed_steps >= total_steps else run_row["status"]
    completed_at = now if new_status == "COMPLETED" else None

    conn.execute(
        """
        UPDATE attack_runs
        SET participant_ids_json = ?,
            generated_message_ids_json = ?,
            generated_relationship_ids_json = ?,
            detection_flag_ids_json = ?,
            completed_steps = ?,
            status = ?,
            completed_at = COALESCE(?, completed_at),
            updated_at = ?
        WHERE run_id = ?
        """,
        (
            json.dumps(participants),
            json.dumps(msg_ids),
            json.dumps(rel_ids),
            json.dumps(flag_ids),
            completed_steps,
            new_status,
            completed_at,
            now,
            run_row["run_id"],
        ),
    )
    updated = conn.execute("SELECT * FROM attack_runs WHERE run_id = ?", (run_row["run_id"],)).fetchone()
    return _hydrate_run(conn, updated)


def launch_attack_run(
    conn: sqlite3.Connection,
    vault: KeyVault,
    *,
    scenario_id: str | None = None,
    config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    sim = conn.execute("SELECT status FROM simulation_state WHERE id = 1").fetchone()
    if sim["status"] == "STOPPED":
        raise HTTPException(status_code=409, detail="Simulation is STOPPED; reset demo before launching attacks.")

    mode = "quick" if scenario_id else "custom"
    merged: dict[str, Any] = dict(config or {})
    scenario_name = f"Custom: {merged.get('strategy', 'attack')}"

    if scenario_id:
        sc = next((s for s in QUICK_SCENARIOS if s["scenario_id"] == scenario_id), None)
        if sc is None:
            raise HTTPException(status_code=404, detail=f"Unknown quick scenario: {scenario_id}")
        scenario_name = sc["name"]
        merged.setdefault("strategy", sc["strategy"])
        merged.setdefault("scale", sc["default_scale"])
        merged.setdefault("intensity", sc["default_intensity"])
        merged.setdefault("execution_mode", "immediate")
        merged.setdefault("attacker_mode", "new_identities")

    target_row = _validate_config(conn, merged)
    total_steps = 1 if merged["strategy"] == "impersonation" else int(merged["scale"])
    if merged.get("attacker_mode") == "existing_resident":
        total_steps = min(total_steps, 3)

    run_id = new_id("atk")
    now = format_utc()
    conn.execute(
        """
        INSERT INTO attack_runs (
            run_id, scenario_name, strategy, mode, config_json,
            target_resident_id, total_steps, completed_steps, status, started_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, 0, 'RUNNING', ?, ?)
        """,
        (
            run_id,
            scenario_name,
            merged["strategy"],
            mode,
            json.dumps(merged),
            target_row["resident_id"],
            total_steps,
            now,
            now,
        ),
    )

    if merged["execution_mode"] == "immediate":
        for _ in range(total_steps):
            row = conn.execute("SELECT * FROM attack_runs WHERE run_id = ?", (run_id,)).fetchone()
            _run_one_step(conn, vault, row)
    else:
        # Gradual mode runs first step immediately; remaining steps require ADVANCE while RUNNING
        row = conn.execute("SELECT * FROM attack_runs WHERE run_id = ?", (run_id,)).fetchone()
        _run_one_step(conn, vault, row)

    final_row = conn.execute("SELECT * FROM attack_runs WHERE run_id = ?", (run_row_id := run_id,)).fetchone()
    return _hydrate_run(conn, final_row)


def control_attack_run(conn: sqlite3.Connection, vault: KeyVault, run_id: str, action: str) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM attack_runs WHERE run_id = ?", (run_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Attack run not found.")
    now = format_utc()
    cur_status = row["status"]

    if action == "PAUSE":
        if cur_status != "RUNNING":
            raise HTTPException(status_code=409, detail=f"Cannot pause run in state {cur_status}.")
        conn.execute("UPDATE attack_runs SET status = 'PAUSED', updated_at = ? WHERE run_id = ?", (now, run_id))
    elif action == "RESUME":
        if cur_status != "PAUSED":
            raise HTTPException(status_code=409, detail=f"Cannot resume run in state {cur_status}.")
        conn.execute("UPDATE attack_runs SET status = 'RUNNING', updated_at = ? WHERE run_id = ?", (now, run_id))
    elif action == "STOP":
        conn.execute(
            "UPDATE attack_runs SET status = 'STOPPED', completed_at = COALESCE(completed_at, ?), updated_at = ? WHERE run_id = ?",
            (now, now, run_id),
        )
    elif action == "ADVANCE":
        if cur_status != "RUNNING":
            raise HTTPException(status_code=409, detail=f"Cannot advance run while {cur_status}.")
        return _run_one_step(conn, vault, row)
    else:
        raise HTTPException(status_code=400, detail=f"Unsupported action: {action}")

    updated = conn.execute("SELECT * FROM attack_runs WHERE run_id = ?", (run_id,)).fetchone()
    return _hydrate_run(conn, updated)


def safe_reset_attack_run(conn: sqlite3.Connection, run_id: str) -> dict[str, Any]:
    """Safely stop run and suspend only simulated fake accounts it created.

    Never deletes historical messages, flags, genuine residents, or investigations.
    """
    row = conn.execute("SELECT * FROM attack_runs WHERE run_id = ?", (run_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Attack run not found.")
    participants = json.loads(row["participant_ids_json"])
    for pid in participants:
        conn.execute(
            "UPDATE residents SET status = 'SUSPENDED', trust_status = 'RESTRICTED' WHERE resident_id = ? AND is_fake_account = 1",
            (pid,),
        )
    now = format_utc()
    conn.execute(
        "UPDATE attack_runs SET status = 'STOPPED', completed_at = COALESCE(completed_at, ?), updated_at = ? WHERE run_id = ?",
        (now, now, run_id),
    )
    updated = conn.execute("SELECT * FROM attack_runs WHERE run_id = ?", (run_id,)).fetchone()
    return _hydrate_run(conn, updated)
