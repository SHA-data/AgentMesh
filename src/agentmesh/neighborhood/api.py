"""FastAPI backend for the AgentMesh Neighborhood Social Simulation (serves UI at /)."""

from __future__ import annotations

import asyncio
import json
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from agentmesh.neighborhood.attack_lab import (
    QUICK_SCENARIOS,
    control_attack_run,
    launch_attack_run,
    list_attack_runs,
    safe_reset_attack_run,
)
from agentmesh.neighborhood.db import (
    get_conn,
    init_neighborhood_db,
    tx,
)
from agentmesh.neighborhood.investigations import (
    add_evidence_item,
    apply_case_outcome,
    create_or_get_investigation,
    hydrate_investigation,
    list_investigations,
    remove_evidence_item,
    submit_verdict,
)
from agentmesh.neighborhood.llm import GroqDialogueClient
from agentmesh.neighborhood.memory import (
    ShortTermMemoryBuffer,
    ensure_resident_personality_defaults,
    get_resident_memories,
    get_traits,
)
from agentmesh.neighborhood.simulation import (
    ALLOWED_REACTIONS,
    KeyVault,
    add_reaction,
    seed_neighborhood,
    step_simulation,
    trigger_attack,
)
from agentmesh.security import format_utc, public_key_fingerprint

WEB_DIR = Path(__file__).parent / "web"


class SimControlReq(BaseModel):
    action: Literal["START", "PAUSE", "RESUME", "STOP", "STEP"]
    reason: str = Field(default="Moderator action", max_length=300)


class LLMToggleReq(BaseModel):
    enabled: bool


class FlagResolveReq(BaseModel):
    action: Literal["CONFIRM", "SUSPEND", "DISMISS"]


class ResidentStatusReq(BaseModel):
    status: Literal["ACTIVE", "SUSPENDED", "REVOKED"]


class InvestigationCreateReq(BaseModel):
    flag_id: str | None = None
    relationship_id: str | None = None
    target_resident_id: str | None = None
    title: str | None = None
    description: str | None = None


class EvidenceAddReq(BaseModel):
    record_type: Literal["resident", "relationship", "message", "flag", "trust_event"]
    record_id: str


class VerdictReq(BaseModel):
    verdict: Literal["GENUINE", "SUSPICIOUS", "INCONCLUSIVE"]
    confidence: Literal["LOW", "MEDIUM", "HIGH"] = "MEDIUM"
    explanation: str | None = Field(default="", max_length=1000)


class CaseOutcomeReq(BaseModel):
    action: Literal["MARK_REVIEWED", "ESCALATE", "CLOSE_NO_ACTION"]


class ReactionReq(BaseModel):
    reaction: str = Field(..., min_length=1, max_length=8)
    resident_id: str | None = None


class AttackLabLaunchReq(BaseModel):
    scenario_id: str | None = None
    config: dict[str, Any] = Field(default_factory=dict)


class AttackLabControlReq(BaseModel):
    action: Literal["PAUSE", "RESUME", "STOP", "ADVANCE"]


def create_neighborhood_app(
    db_path: str | Path | None = None,
    keys_path: str | Path | None = None,
    enable_bg_loop: bool = True,
) -> FastAPI:
    resolved_db = Path(db_path or os.environ.get("AGENTMESH_NEIGHBORHOOD_DB", "data/neighborhood.db"))
    resolved_keys = Path(keys_path or os.environ.get("AGENTMESH_NEIGHBORHOOD_KEYS", ".keys/neighborhood/keys.json"))
    init_neighborhood_db(resolved_db)

    vault = KeyVault(resolved_keys)
    groq = GroqDialogueClient()
    stm = ShortTermMemoryBuffer()

    # Seed on startup if empty and backfill personality defaults for pre-existing DBs
    conn = get_conn(resolved_db)
    try:
        with tx(conn):
            seed_neighborhood(conn, vault)
            ensure_resident_personality_defaults(conn)
    finally:
        conn.close()

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        stop_event = asyncio.Event()

        async def sim_loop():
            while not stop_event.is_set():
                await asyncio.sleep(3.5)
                try:
                    c = get_conn(resolved_db)
                    try:
                        with tx(c):
                            step_simulation(c, vault, groq, force=False, stm=stm)
                    finally:
                        c.close()
                except Exception:
                    pass

        task = asyncio.create_task(sim_loop()) if enable_bg_loop else None
        try:
            yield
        finally:
            stop_event.set()
            if task:
                task.cancel()

    app = FastAPI(title="AgentMesh — Neighborhood Social Simulation", version="3.0.0", lifespan=lifespan)
    app.state.db_path = resolved_db
    app.state.vault = vault
    app.state.groq = groq

    def _classify_relationship_status(rel: dict[str, Any], a: dict[str, Any], b: dict[str, Any], flag_count: int) -> tuple[str, str]:
        """Compute display_status and plain-English reason without altering trust scoring."""
        if a["status"] in ("SUSPENDED", "REVOKED") or b["status"] in ("SUSPENDED", "REVOKED"):
            return "blocked", "One or both accounts are suspended or revoked by moderation."
        rtype = (rel["relation_type"] or "").lower()
        if rel["verified"]:
            return "verified", "Backed by completed, mutually signed neighbor favors."
        if rtype == "suspicious_link" or flag_count > 0 or a["is_fake_account"] or b["is_fake_account"]:
            return "suspicious", "Unverified link with fraud/Sybil warning signals (fake/new account, shared origin, or flagged reviews)."
        if rtype in ("claimed_relative", "family", "friend"):
            return "claimed", f"Declared as '{rel['relation_type']}' without independent verification or completed favors."
        return "unverified", "Relationship is unverified and has no completed mutually signed favors yet."

    def _snapshot(conn) -> dict[str, Any]:
        sim_row = conn.execute("SELECT * FROM simulation_state WHERE id = 1").fetchone()
        residents = [
            dict(r)
            for r in conn.execute(
                "SELECT resident_id, name, house_name, house_color, house_x, house_y, "
                "avatar_emoji, avatar_color, personality, goal, bio, archetype, "
                "public_key, is_verified, is_fake_account, claimed_relation, "
                "claimed_target_id, origin_cluster, status, reputation_score, "
                "popularity_score, trust_status, min_trust_threshold, created_tick, created_at "
                "FROM residents ORDER BY is_fake_account ASC, created_at ASC"
            ).fetchall()
        ]
        res_by_id = {r["resident_id"]: r for r in residents}
        relationships = []
        for raw_rel in conn.execute("SELECT * FROM relationships").fetchall():
            rd = dict(raw_rel)
            a = res_by_id.get(rd["source_id"])
            b = res_by_id.get(rd["target_id"])
            if a and b:
                fc = conn.execute(
                    """
                    SELECT COUNT(*) AS cnt FROM flags
                    WHERE (subject_id = ? AND target_id = ?) OR (subject_id = ? AND target_id = ?)
                    """,
                    (rd["source_id"], rd["target_id"], rd["target_id"], rd["source_id"]),
                ).fetchone()["cnt"]
                ds, _reason = _classify_relationship_status(rd, a, b, int(fc))
                rd["display_status"] = ds
            else:
                rd["display_status"] = "unverified"
            relationships.append(rd)
        msgs_raw = conn.execute(
            "SELECT * FROM messages ORDER BY tick DESC, created_at DESC LIMIT 120"
        ).fetchall()
        messages = []
        for m in msgs_raw:
            d = dict(m)
            d["flag_codes"] = json.loads(d.pop("flag_codes_json", "[]"))
            d["mentions"] = json.loads(d.pop("mentions_json", "[]"))
            rxn_rows = conn.execute(
                "SELECT reaction, COUNT(*) AS cnt, GROUP_CONCAT(resident_name, ', ') AS names "
                "FROM message_reactions WHERE message_id = ? GROUP BY reaction",
                (d["message_id"],),
            ).fetchall()
            d["reactions"] = [
                {"reaction": rr["reaction"], "count": int(rr["cnt"]), "names": rr["names"] or ""}
                for rr in rxn_rows
            ]
            messages.append(d)
        interactions = [
            dict(i)
            for i in conn.execute("SELECT * FROM interactions ORDER BY created_at DESC LIMIT 30").fetchall()
        ]
        flags_raw = conn.execute("SELECT * FROM flags ORDER BY created_at DESC LIMIT 50").fetchall()
        flags = []
        for f in flags_raw:
            d = dict(f)
            d["signals"] = json.loads(d.pop("signals_json", "[]"))
            flags.append(d)

        return {
            "simulation": dict(sim_row),
            "llm": groq.status_dict(bool(sim_row["llm_enabled"])),
            "residents": residents,
            "relationships": relationships,
            "messages": messages,
            "interactions": interactions,
            "flags": flags,
        }

    @app.get("/api/state")
    def api_state() -> dict[str, Any]:
        conn = get_conn(resolved_db)
        try:
            return _snapshot(conn)
        finally:
            conn.close()

    @app.get("/api/residents/{resident_id}")
    def api_resident_profile(resident_id: str) -> dict[str, Any]:
        conn = get_conn(resolved_db)
        try:
            r = conn.execute("SELECT * FROM residents WHERE resident_id = ?", (resident_id,)).fetchone()
            if r is None:
                raise HTTPException(status_code=404, detail="Resident not found")
            res_dict = dict(r)
            try:
                pk_fp = public_key_fingerprint(res_dict["public_key"])
            except Exception:
                pk_fp = None

            events = [
                dict(e)
                for e in conn.execute(
                    "SELECT * FROM trust_events WHERE resident_id = ? ORDER BY created_at DESC LIMIT 50",
                    (resident_id,),
                ).fetchall()
            ]
            posts = []
            for m in conn.execute(
                "SELECT * FROM messages WHERE sender_id = ? OR target_id = ? ORDER BY tick DESC, created_at DESC LIMIT 30",
                (resident_id, resident_id),
            ).fetchall():
                d = dict(m)
                d["flag_codes"] = json.loads(d.pop("flag_codes_json", "[]"))
                posts.append(d)

            interactions = [
                dict(i)
                for i in conn.execute(
                    """
                    SELECT i.*, req.name AS requester_name, hlp.name AS helper_name
                    FROM interactions i
                    JOIN residents req ON req.resident_id = i.requester_id
                    JOIN residents hlp ON hlp.resident_id = i.helper_id
                    WHERE i.requester_id = ? OR i.helper_id = ?
                    ORDER BY i.tick DESC, i.created_at DESC LIMIT 30
                    """,
                    (resident_id, resident_id),
                ).fetchall()
            ]
            verified_interactions = [i for i in interactions if i["status"] == "COMPLETED" and i["verified"] == 1]

            rels = []
            for rel in conn.execute(
                """
                SELECT r.*,
                       a.name AS source_name, a.avatar_emoji AS source_avatar, a.avatar_color AS source_color,
                       a.is_verified AS source_verified, a.is_fake_account AS source_is_fake,
                       b.name AS target_name, b.avatar_emoji AS target_avatar, b.avatar_color AS target_color,
                       b.is_verified AS target_verified, b.is_fake_account AS target_is_fake
                FROM relationships r
                JOIN residents a ON a.resident_id = r.source_id
                JOIN residents b ON b.resident_id = r.target_id
                WHERE r.source_id = ? OR r.target_id = ?
                """,
                (resident_id, resident_id),
            ).fetchall():
                rel_d = dict(rel)
                pair_cnt = conn.execute(
                    """
                    SELECT COUNT(*) AS cnt FROM interactions
                    WHERE status = 'COMPLETED' AND verified = 1
                      AND ((requester_id = ? AND helper_id = ?) OR (requester_id = ? AND helper_id = ?))
                    """,
                    (rel_d["source_id"], rel_d["target_id"], rel_d["target_id"], rel_d["source_id"]),
                ).fetchone()["cnt"]
                rel_d["verified_interaction_count"] = int(pair_cnt)
                rels.append(rel_d)

            flags = []
            for f in conn.execute(
                """
                SELECT * FROM flags
                WHERE subject_id = ? OR target_id = ?
                ORDER BY created_at DESC LIMIT 40
                """,
                (resident_id, resident_id),
            ).fetchall():
                fd = dict(f)
                fd["signals"] = json.loads(fd.pop("signals_json", "[]"))
                flags.append(fd)

            # Real reputation breakdown from stored trust events & messages
            all_te_rows = conn.execute(
                "SELECT event_type, score_delta FROM trust_events WHERE resident_id = ?",
                (resident_id,),
            ).fetchall()
            pos_delta = round(sum(float(x["score_delta"]) for x in all_te_rows if float(x["score_delta"]) > 0), 1)
            neg_delta = round(sum(float(x["score_delta"]) for x in all_te_rows if float(x["score_delta"]) < 0), 1)
            pos_count = sum(1 for x in all_te_rows if float(x["score_delta"]) > 0)
            neg_count = sum(1 for x in all_te_rows if float(x["score_delta"]) < 0)
            current_trust = float(res_dict["reputation_score"])
            initial_trust = round(max(0.0, min(100.0, current_trust - pos_delta - neg_delta)), 1)

            rejected_endorsements = conn.execute(
                """
                SELECT COUNT(*) AS cnt FROM messages
                WHERE (sender_id = ? OR target_id = ?) AND channel = 'review' AND review_status IN ('FLAGGED', 'REJECTED')
                """,
                (resident_id, resident_id),
            ).fetchone()["cnt"]
            suspicious_reviews = conn.execute(
                """
                SELECT COUNT(*) AS cnt FROM messages
                WHERE (sender_id = ? OR target_id = ?) AND channel = 'review' AND is_flagged = 1
                """,
                (resident_id, resident_id),
            ).fetchone()["cnt"]

            reputation_breakdown = {
                "initial_trust": initial_trust,
                "positive_delta": pos_delta,
                "negative_delta": neg_delta,
                "positive_count": pos_count,
                "negative_count": neg_count,
                "rejected_endorsements": int(rejected_endorsements),
                "suspicious_reviews": int(suspicious_reviews),
                "current_trust": current_trust,
            }

            # Chronological audit history built strictly from actual DB records
            audit_history: list[dict[str, Any]] = [
                {
                    "timestamp": res_dict["created_at"],
                    "tick": int(res_dict["created_tick"]),
                    "category": "identity",
                    "title": "Resident registered"
                    + (" (Ed25519 verified)" if res_dict["is_verified"] else " (unverified account)"),
                    "detail": f"House: {res_dict['house_name']}",
                    "message_id": None,
                }
            ]
            for i in interactions:
                audit_history.append(
                    {
                        "timestamp": i["completed_at"] or i["created_at"],
                        "tick": int(i["tick"]),
                        "category": "interaction",
                        "title": f"Favor {i['status'].lower()}: {i['title']}",
                        "detail": f"{i['helper_name']} helped {i['requester_name']}"
                        + (" · mutually signed" if i["verified"] else ""),
                        "message_id": None,
                    }
                )
            for e in events:
                sign = "+" if float(e["score_delta"]) >= 0 else ""
                audit_history.append(
                    {
                        "timestamp": e["created_at"],
                        "tick": int(e["tick"]),
                        "category": "reputation",
                        "title": f"Reputation updated ({sign}{e['score_delta']})",
                        "detail": e["reason"],
                        "message_id": e["evidence_ref"] if str(e["evidence_ref"] or "").startswith("msg_") else None,
                    }
                )
            for f in flags:
                audit_history.append(
                    {
                        "timestamp": f["created_at"],
                        "tick": None,
                        "category": "security",
                        "title": f"Suspicious activity flagged: {f['flag_type']}",
                        "detail": f["explanation"],
                        "message_id": f["message_id"],
                    }
                )
            for m in posts:
                if m["channel"] == "review":
                    direction = "Received review" if m["target_id"] == resident_id else "Posted review"
                    suffix = " (flagged · +0 trust)" if m["is_flagged"] else ""
                    audit_history.append(
                        {
                            "timestamp": m["created_at"],
                            "tick": int(m["tick"]),
                            "category": "review" if not m["is_flagged"] else "security",
                            "title": f"{direction}{suffix}",
                            "detail": m["content"][:120],
                            "message_id": m["message_id"],
                        }
                    )
            audit_history.sort(key=lambda item: (item["timestamp"] or ""), reverse=True)

            # Separate hidden motive cleanly inside memory_and_personality (Investigator View only!)
            hidden_motive = res_dict.pop("hidden_motive", None)
            traits = get_traits(res_dict)
            interests = json.loads(res_dict.get("interests_json") or "[]")
            long_term_memories = get_resident_memories(conn, resident_id, limit=15)
            short_term_memories = stm.get(resident_id)

            return {
                "resident": res_dict,
                "public_key_fingerprint": pk_fp,
                "trust_events": events,
                "messages": posts,
                "relationships": rels,
                "verified_interactions": verified_interactions,
                "flags": flags,
                "reputation_breakdown": reputation_breakdown,
                "audit_history": audit_history[:40],
                "memory_and_personality": {
                    "traits": traits,
                    "interests": interests,
                    "public_goal": res_dict.get("goal"),
                    "hidden_motive": hidden_motive,
                    "short_term_memories": short_term_memories,
                    "long_term_memories": long_term_memories,
                },
            }
        finally:
            conn.close()

    @app.get("/api/relationships/{relationship_id}")
    def api_relationship_detail(relationship_id: str) -> dict[str, Any]:
        conn = get_conn(resolved_db)
        try:
            rel_row = conn.execute(
                "SELECT * FROM relationships WHERE relationship_id = ?", (relationship_id,)
            ).fetchone()
            if rel_row is None:
                raise HTTPException(status_code=404, detail="Relationship not found")
            rel = dict(rel_row)
            a_id, b_id = rel["source_id"], rel["target_id"]

            def _pub_res(rid: str) -> dict[str, Any]:
                row = conn.execute(
                    "SELECT resident_id, name, house_name, avatar_emoji, avatar_color, "
                    "is_verified, is_fake_account, claimed_relation, origin_cluster, "
                    "status, reputation_score, popularity_score, trust_status, created_tick, created_at "
                    "FROM residents WHERE resident_id = ?",
                    (rid,),
                ).fetchone()
                return dict(row) if row else {"resident_id": rid, "name": "Unknown", "status": "UNKNOWN"}

            res_a = _pub_res(a_id)
            res_b = _pub_res(b_id)

            interactions = [
                dict(i)
                for i in conn.execute(
                    """
                    SELECT i.*, req.name AS requester_name, hlp.name AS helper_name
                    FROM interactions i
                    JOIN residents req ON req.resident_id = i.requester_id
                    JOIN residents hlp ON hlp.resident_id = i.helper_id
                    WHERE (i.requester_id = ? AND i.helper_id = ?) OR (i.requester_id = ? AND i.helper_id = ?)
                    ORDER BY i.tick DESC, i.created_at DESC
                    """,
                    (a_id, b_id, b_id, a_id),
                ).fetchall()
            ]
            verified_interactions = [i for i in interactions if i["status"] == "COMPLETED" and i["verified"] == 1]

            msgs = []
            for m in conn.execute(
                """
                SELECT * FROM messages
                WHERE (sender_id = ? AND target_id = ?) OR (sender_id = ? AND target_id = ?)
                ORDER BY tick DESC, created_at DESC LIMIT 30
                """,
                (a_id, b_id, b_id, a_id),
            ).fetchall():
                md = dict(m)
                md["flag_codes"] = json.loads(md.pop("flag_codes_json", "[]"))
                msgs.append(md)

            flags = []
            for f in conn.execute(
                """
                SELECT * FROM flags
                WHERE (subject_id = ? AND target_id = ?) OR (subject_id = ? AND target_id = ?)
                ORDER BY created_at DESC LIMIT 30
                """,
                (a_id, b_id, b_id, a_id),
            ).fetchall():
                fd = dict(f)
                fd["signals"] = json.loads(fd.pop("signals_json", "[]"))
                flags.append(fd)

            display_status, status_reason = _classify_relationship_status(rel, res_a, res_b, len(flags))
            rel["display_status"] = display_status
            rel["status_reason"] = status_reason

            # Compute honest evidence summary
            endorsement_senders = {m["sender_id"] for m in msgs if m["channel"] == "review" and not m["is_flagged"]}
            mutual_endorsements = 1 if len(endorsement_senders) == 2 else 0
            signed_msgs = sum(1 for m in msgs if m["signature_valid"] == 1)
            unverified_claims = 1 if not rel["verified"] else 0

            last_ts = None
            last_tick = None
            candidates = []
            for i in interactions:
                candidates.append((i["completed_at"] or i["created_at"], i["tick"]))
            for m in msgs:
                candidates.append((m["created_at"], m["tick"]))
            if candidates:
                candidates.sort(key=lambda x: x[0] or "", reverse=True)
                last_ts, last_tick = candidates[0]

            # Deterministic warning signals from actual records
            suspicious_signals: list[dict[str, str]] = []
            if not rel["verified"]:
                suspicious_signals.append({
                    "code": "ONE_SIDED_OR_UNVERIFIED_CLAIM",
                    "explanation": "Relationship claim is not independently established by verified mutual interactions.",
                })
            if res_a.get("origin_cluster") and res_a.get("origin_cluster") == res_b.get("origin_cluster"):
                suspicious_signals.append({
                    "code": "SHARED_ORIGIN_CLUSTER",
                    "explanation": "Both accounts share the same origin cluster/device fingerprint.",
                })
            if res_a.get("is_fake_account") or res_b.get("is_fake_account"):
                suspicious_signals.append({
                    "code": "NEW_OR_POPUP_ACCOUNT",
                    "explanation": "At least one participant is a newly created unverified/pop-up account claiming an established tie.",
                })
            if res_a.get("status") in ("SUSPENDED", "REVOKED") or res_b.get("status") in ("SUSPENDED", "REVOKED"):
                suspicious_signals.append({
                    "code": "BLOCKED_OR_SUSPENDED_ACCOUNT",
                    "explanation": "One or both accounts have been suspended or revoked by moderation.",
                })
            for f in flags:
                suspicious_signals.append({
                    "code": f["flag_type"],
                    "explanation": f["explanation"],
                })

            # Chronological relationship history from actual records
            history: list[dict[str, Any]] = [
                {
                    "timestamp": rel["created_at"],
                    "tick": None,
                    "title": f"Relationship recorded ({rel['relation_type']})",
                    "detail": f"Status: {display_status.upper()} — {status_reason}",
                    "message_id": None,
                    "category": "claim" if not rel["verified"] else "verified",
                }
            ]
            for i in interactions:
                history.append({
                    "timestamp": i["completed_at"] or i["created_at"],
                    "tick": i["tick"],
                    "title": f"Favor {i['status'].lower()}: {i['title']}",
                    "detail": f"{i['helper_name']} helped {i['requester_name']}" + (" · mutually signed" if i["verified"] else ""),
                    "message_id": None,
                    "category": "interaction",
                })
            for m in msgs:
                history.append({
                    "timestamp": m["created_at"],
                    "tick": m["tick"],
                    "title": f"{m['sender_name']} posted {m['channel']}" + (" (flagged)" if m["is_flagged"] else ""),
                    "detail": m["content"][:120],
                    "message_id": m["message_id"],
                    "category": "security" if m["is_flagged"] else "message",
                })
            for f in flags:
                history.append({
                    "timestamp": f["created_at"],
                    "tick": None,
                    "title": f"Suspicious activity flagged: {f['flag_type']}",
                    "detail": f["explanation"],
                    "message_id": f["message_id"],
                    "category": "security",
                })
            history.sort(key=lambda h: h["timestamp"] or "", reverse=True)

            return {
                "relationship": rel,
                "resident_a": res_a,
                "resident_b": res_b,
                "display_status": display_status,
                "status_reason": status_reason,
                "last_interaction_at": last_ts,
                "last_interaction_tick": last_tick,
                "evidence_summary": {
                    "verified_interactions_count": len(verified_interactions),
                    "mutual_endorsements": mutual_endorsements > 0,
                    "signed_messages_count": signed_msgs,
                    "unverified_claims_count": unverified_claims,
                    "suspicious_flags_count": len(flags),
                },
                "verified_interactions": verified_interactions,
                "messages": msgs,
                "flags": flags,
                "suspicious_signals": suspicious_signals,
                "history": history[:35],
            }
        finally:
            conn.close()

    @app.post("/api/simulation/control")
    def api_sim_control(req: SimControlReq) -> dict[str, Any]:
        conn = get_conn(resolved_db)
        try:
            with tx(conn):
                sim = conn.execute("SELECT * FROM simulation_state WHERE id = 1").fetchone()
                current = sim["status"]
                now = format_utc()

                if req.action == "STEP":
                    if current == "STOPPED":
                        raise HTTPException(status_code=409, detail="Cannot step a STOPPED simulation. Reset demo first.")
                    step_res = step_simulation(conn, vault, groq, force=True, stm=stm)
                    return {"step": step_res, "state": _snapshot(conn)}

                if req.action in ("START", "RESUME"):
                    if current == "STOPPED" and req.action == "RESUME":
                        raise HTTPException(status_code=409, detail="STOPPED simulation cannot be resumed; reset demo to restart.")
                    target = "RUNNING"
                elif req.action == "PAUSE":
                    if current == "STOPPED":
                        raise HTTPException(status_code=409, detail="Simulation is already STOPPED.")
                    target = "PAUSED"
                elif req.action == "STOP":
                    target = "STOPPED"
                else:
                    raise HTTPException(status_code=400, detail="Unsupported action")

                conn.execute(
                    "UPDATE simulation_state SET status = ?, reason = ?, updated_at = ? WHERE id = 1",
                    (target, req.reason, now),
                )
                return _snapshot(conn)
        finally:
            conn.close()

    @app.post("/api/simulation/llm")
    def api_toggle_llm(req: LLMToggleReq) -> dict[str, Any]:
        conn = get_conn(resolved_db)
        try:
            with tx(conn):
                conn.execute(
                    "UPDATE simulation_state SET llm_enabled = ?, updated_at = ? WHERE id = 1",
                    (1 if req.enabled else 0, format_utc()),
                )
                return {"llm": groq.status_dict(req.enabled)}
        finally:
            conn.close()

    @app.post("/api/simulation/reset")
    def api_reset() -> dict[str, Any]:
        conn = get_conn(resolved_db)
        try:
            with tx(conn):
                conn.execute("DELETE FROM resident_memories")
                conn.execute("DELETE FROM attack_runs")
                stm._buffers.clear()
                conn.execute("DELETE FROM message_reactions")
                conn.execute("DELETE FROM investigation_evidence")
                conn.execute("DELETE FROM investigations")
                conn.execute("DELETE FROM flags")
                conn.execute("DELETE FROM trust_events")
                conn.execute("DELETE FROM messages")
                conn.execute("DELETE FROM interactions")
                conn.execute("DELETE FROM relationships")
                conn.execute("DELETE FROM used_nonces")
                conn.execute("DELETE FROM residents")
                conn.execute(
                    "UPDATE simulation_state SET status = 'PAUSED', tick = 0, reason = 'Demo reset', updated_at = ? WHERE id = 1",
                    (format_utc(),),
                )
                vault.clear()
                seed_neighborhood(conn, vault)
                return _snapshot(conn)
        finally:
            conn.close()

    @app.post("/api/attacks/{attack_type}")
    def api_trigger_attack(attack_type: str) -> dict[str, Any]:
        conn = get_conn(resolved_db)
        try:
            with tx(conn):
                sim = conn.execute("SELECT status FROM simulation_state WHERE id = 1").fetchone()
                if sim["status"] == "STOPPED":
                    raise HTTPException(status_code=409, detail="Simulation is STOPPED.")
                try:
                    outcome = trigger_attack(conn, vault, attack_type)
                except ValueError as exc:
                    raise HTTPException(status_code=400, detail=str(exc)) from exc
                return {"outcome": outcome, "state": _snapshot(conn)}
        finally:
            conn.close()

    @app.post("/api/flags/{flag_id}/resolve")
    def api_resolve_flag(flag_id: str, req: FlagResolveReq) -> dict[str, Any]:
        conn = get_conn(resolved_db)
        try:
            with tx(conn):
                flg = conn.execute("SELECT * FROM flags WHERE flag_id = ?", (flag_id,)).fetchone()
                if flg is None:
                    raise HTTPException(status_code=404, detail="Flag not found")
                now = format_utc()
                new_status = "DISMISSED" if req.action == "DISMISS" else "CONFIRMED"
                conn.execute(
                    "UPDATE flags SET status = ?, resolved_at = ? WHERE flag_id = ?",
                    (new_status, now, flag_id),
                )
                if flg["message_id"]:
                    msg_status = "DISMISSED" if req.action == "DISMISS" else "REJECTED"
                    conn.execute(
                        "UPDATE messages SET review_status = ? WHERE message_id = ?",
                        (msg_status, flg["message_id"]),
                    )
                if req.action == "SUSPEND":
                    conn.execute(
                        "UPDATE residents SET status = 'SUSPENDED', trust_status = 'RESTRICTED' WHERE resident_id = ?",
                        (flg["subject_id"],),
                    )
                return _snapshot(conn)
        finally:
            conn.close()

    @app.post("/api/residents/{resident_id}/status")
    def api_resident_status(resident_id: str, req: ResidentStatusReq) -> dict[str, Any]:
        conn = get_conn(resolved_db)
        try:
            with tx(conn):
                row = conn.execute("SELECT * FROM residents WHERE resident_id = ?", (resident_id,)).fetchone()
                if row is None:
                    raise HTTPException(status_code=404, detail="Resident not found")
                t_status = "RESTRICTED" if req.status in ("SUSPENDED", "REVOKED") else row["trust_status"]
                conn.execute(
                    "UPDATE residents SET status = ?, trust_status = ? WHERE resident_id = ?",
                    (req.status, t_status, resident_id),
                )
                return _snapshot(conn)
        finally:
            conn.close()

    @app.post("/api/messages/{message_id}/like")
    def api_like_message(message_id: str) -> dict[str, Any]:
        """Liking increases raw Popularity ONLY — never Evidence-Backed Trust."""
        conn = get_conn(resolved_db)
        try:
            with tx(conn):
                m = conn.execute("SELECT * FROM messages WHERE message_id = ?", (message_id,)).fetchone()
                if m is None:
                    raise HTTPException(status_code=404, detail="Message not found")
                conn.execute("UPDATE messages SET likes_count = likes_count + 1 WHERE message_id = ?", (message_id,))
                target = m["target_id"] or m["sender_id"]
                conn.execute(
                    "UPDATE residents SET popularity_score = popularity_score + 1.0 WHERE resident_id = ?",
                    (target,),
                )
                return _snapshot(conn)
        finally:
            conn.close()

    @app.post("/api/messages/{message_id}/react")
    def api_react_message(message_id: str, req: ReactionReq) -> dict[str, Any]:
        """Add an idempotent emoji reaction; never affects trust or reputation."""
        if req.reaction not in ALLOWED_REACTIONS:
            raise HTTPException(status_code=400, detail=f"Reaction must be one of {ALLOWED_REACTIONS}")
        conn = get_conn(resolved_db)
        try:
            with tx(conn):
                m = conn.execute("SELECT 1 FROM messages WHERE message_id = ?", (message_id,)).fetchone()
                if m is None:
                    raise HTTPException(status_code=404, detail="Message not found")
                rid = req.resident_id or "moderator"
                if req.resident_id:
                    rr = conn.execute("SELECT name FROM residents WHERE resident_id = ?", (req.resident_id,)).fetchone()
                    rname = rr["name"] if rr else req.resident_id
                else:
                    rname = "Moderator"
                inserted = add_reaction(
                    conn,
                    message_id=message_id,
                    resident_id=rid,
                    resident_name=rname,
                    reaction=req.reaction,
                )
                return {"added": inserted, "state": _snapshot(conn)}
        finally:
            conn.close()

    # -----------------------------------------------------------------------
    # Enhancement 3: Neighborhood Investigation Mode endpoints
    # -----------------------------------------------------------------------

    @app.get("/api/investigations")
    def api_list_investigations() -> dict[str, Any]:
        conn = get_conn(resolved_db)
        try:
            return {"investigations": list_investigations(conn)}
        finally:
            conn.close()

    @app.post("/api/investigations")
    def api_create_investigation(req: InvestigationCreateReq) -> dict[str, Any]:
        conn = get_conn(resolved_db)
        try:
            with tx(conn):
                case = create_or_get_investigation(
                    conn,
                    flag_id=req.flag_id,
                    relationship_id=req.relationship_id,
                    target_resident_id=req.target_resident_id,
                    title=req.title,
                    description=req.description,
                )
                return {"case": case}
        finally:
            conn.close()

    @app.get("/api/investigations/{case_id}")
    def api_get_investigation(case_id: str) -> dict[str, Any]:
        conn = get_conn(resolved_db)
        try:
            return {"case": hydrate_investigation(conn, case_id)}
        finally:
            conn.close()

    @app.post("/api/investigations/{case_id}/evidence")
    def api_add_evidence(case_id: str, req: EvidenceAddReq) -> dict[str, Any]:
        conn = get_conn(resolved_db)
        try:
            with tx(conn):
                case = add_evidence_item(
                    conn,
                    case_id,
                    record_type=req.record_type,
                    record_id=req.record_id,
                )
                return {"case": case}
        finally:
            conn.close()

    @app.delete("/api/investigations/{case_id}/evidence/{evidence_item_id}")
    def api_remove_evidence(case_id: str, evidence_item_id: str) -> dict[str, Any]:
        conn = get_conn(resolved_db)
        try:
            with tx(conn):
                case = remove_evidence_item(conn, case_id, evidence_item_id)
                return {"case": case}
        finally:
            conn.close()

    @app.post("/api/investigations/{case_id}/verdict")
    def api_submit_verdict(case_id: str, req: VerdictReq) -> dict[str, Any]:
        conn = get_conn(resolved_db)
        try:
            with tx(conn):
                case = submit_verdict(
                    conn,
                    case_id,
                    verdict=req.verdict,
                    confidence=req.confidence,
                    explanation=req.explanation,
                )
                return {"case": case}
        finally:
            conn.close()

    @app.post("/api/investigations/{case_id}/outcome")
    def api_case_outcome(case_id: str, req: CaseOutcomeReq) -> dict[str, Any]:
        conn = get_conn(resolved_db)
        try:
            with tx(conn):
                case = apply_case_outcome(conn, case_id, req.action)
                return {"case": case}
        finally:
            conn.close()

    # -----------------------------------------------------------------------
    # Enhancement 5: Interactive Attack Lab endpoints
    # -----------------------------------------------------------------------

    @app.get("/api/attack-lab/scenarios")
    def api_attack_lab_scenarios() -> dict[str, Any]:
        return {"scenarios": QUICK_SCENARIOS}

    @app.get("/api/attack-lab/runs")
    def api_attack_lab_runs() -> dict[str, Any]:
        conn = get_conn(resolved_db)
        try:
            return {"runs": list_attack_runs(conn)}
        finally:
            conn.close()

    @app.post("/api/attack-lab/launch")
    def api_attack_lab_launch(req: AttackLabLaunchReq) -> dict[str, Any]:
        conn = get_conn(resolved_db)
        try:
            with tx(conn):
                run = launch_attack_run(
                    conn,
                    vault,
                    scenario_id=req.scenario_id,
                    config=req.config,
                )
                return {"run": run, "state": _snapshot(conn)}
        finally:
            conn.close()

    @app.post("/api/attack-lab/runs/{run_id}/control")
    def api_attack_lab_control(run_id: str, req: AttackLabControlReq) -> dict[str, Any]:
        conn = get_conn(resolved_db)
        try:
            with tx(conn):
                run = control_attack_run(conn, vault, run_id, req.action)
                return {"run": run, "state": _snapshot(conn)}
        finally:
            conn.close()

    @app.post("/api/attack-lab/runs/{run_id}/reset")
    def api_attack_lab_reset(run_id: str) -> dict[str, Any]:
        conn = get_conn(resolved_db)
        try:
            with tx(conn):
                run = safe_reset_attack_run(conn, run_id)
                return {"run": run, "state": _snapshot(conn)}
        finally:
            conn.close()

    if WEB_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(WEB_DIR)), name="static")

        @app.get("/")
        def serve_index() -> FileResponse:
            return FileResponse(str(WEB_DIR / "index.html"))

    return app
