"""Neighborhood Investigation Mode backend logic (strictly grounded in live DB records)."""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from fastapi import HTTPException

from agentmesh.neighborhood.db import new_id
from agentmesh.security import format_utc


def _evidence_notes(record_type: str, category: str, status: str) -> tuple[str, str]:
    """Return honest (what_it_establishes, what_it_does_not_establish) explanations."""
    if record_type == "resident":
        if status == "verified_fact":
            return (
                "Confirms the account holds a verified Ed25519 cryptographic identity on Oak Street.",
                "Does not by itself prove the account is honest or that its relationship claims are genuine.",
            )
        return (
            "Records an unverified or newly created account profile with limited neighborhood history.",
            "Does not alone prove coordinated fraud without corroborating behavioral evidence.",
        )
    if record_type == "relationship":
        if status == "verified_fact":
            return (
                "Shows a relationship backed by completed, mutually signed neighbor favors.",
                "Does not guarantee real-world family ties beyond the recorded interactions.",
            )
        return (
            "Documents a claimed or unverified link that lacks mutually signed favor history.",
            "Does not prove malicious intent on its own—new neighbors also start unverified.",
        )
    if record_type == "message":
        if status == "suspicious_signal":
            return (
                "Captures a flagged message or endorsement along with its deterministic warning signals.",
                "Does not establish final guilt or innocence without checking the surrounding context.",
            )
        return (
            "Preserves the exact content, sender, channel, and tick of a recorded neighborhood message.",
            "Does not independently verify claims made inside the message text.",
        )
    if record_type == "flag":
        return (
            "Records why AgentMesh's deterministic rules raised a warning signal on this event.",
            "A flag is a risk signal for moderator review, not an automatic conviction.",
        )
    return (
        "Captures a recorded reputation event and its linked source reference.",
        "Does not replace reviewing the underlying interaction or messages.",
    )


def hydrate_investigation(conn: sqlite3.Connection, case_id: str) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM investigations WHERE case_id = ?", (case_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Investigation case not found.")
    case = dict(row)
    case["suggested_leads"] = json.loads(case.pop("suggested_leads_json", "[]"))
    raw_sa = case.pop("system_assessment_json", None)
    case["system_assessment"] = json.loads(raw_sa) if raw_sa else None

    ev_rows = conn.execute(
        "SELECT * FROM investigation_evidence WHERE case_id = ? ORDER BY collected_order ASC",
        (case_id,),
    ).fetchall()
    evidence: list[dict[str, Any]] = []
    for er in ev_rows:
        ed = dict(er)
        est, not_est = _evidence_notes(ed["record_type"], ed["category"], ed["evidence_status"])
        ed["what_it_establishes"] = est
        ed["what_it_does_not_establish"] = not_est
        evidence.append(ed)

    # Lightweight progress counts (informational only, never a required gate)
    counts = {
        "total_evidence": len(evidence),
        "residents": sum(1 for e in evidence if e["record_type"] == "resident"),
        "relationships": sum(1 for e in evidence if e["record_type"] == "relationship"),
        "messages": sum(1 for e in evidence if e["record_type"] == "message"),
        "flags": sum(1 for e in evidence if e["record_type"] == "flag"),
        "trust_events": sum(1 for e in evidence if e["record_type"] == "trust_event"),
    }
    case["evidence"] = evidence
    case["progress"] = counts
    return case


def list_investigations(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute("SELECT case_id FROM investigations ORDER BY updated_at DESC").fetchall()
    return [hydrate_investigation(conn, r["case_id"]) for r in rows]


def create_or_get_investigation(
    conn: sqlite3.Connection,
    *,
    flag_id: str | None = None,
    relationship_id: str | None = None,
    target_resident_id: str | None = None,
    title: str | None = None,
    description: str | None = None,
) -> dict[str, Any]:
    """Create a neutral incident briefing grounded in actual DB records."""
    sim_tick = int(conn.execute("SELECT tick FROM simulation_state WHERE id = 1").fetchone()["tick"])
    now = format_utc()

    derived_target_id = target_resident_id
    derived_flag_id = flag_id
    severity = "MEDIUM"
    case_title = title
    case_desc = description
    leads: list[dict[str, str]] = [
        {"id": "lead_ids", "label": "Inspect involved residents' identities and Trust Passports"},
        {"id": "lead_rels", "label": "Examine claimed vs. verified relationships on the map"},
        {"id": "lead_msgs", "label": "Compare relevant group chat messages and reviews"},
        {"id": "lead_hist", "label": "Check account creation ticks and verified neighbor favors"},
    ]

    if flag_id:
        existing = conn.execute(
            "SELECT case_id FROM investigations WHERE source_flag_id = ? AND status = 'OPEN' LIMIT 1",
            (flag_id,),
        ).fetchone()
        if existing:
            return hydrate_investigation(conn, existing["case_id"])
        flg = conn.execute("SELECT * FROM flags WHERE flag_id = ?", (flag_id,)).fetchone()
        if flg is None:
            raise HTTPException(status_code=404, detail="Source flag not found.")
        derived_target_id = flg["target_id"] or flg["subject_id"]
        severity = flg["severity"]
        target_row = conn.execute(
            "SELECT name FROM residents WHERE resident_id = ?", (derived_target_id,)
        ).fetchone()
        t_name = target_row["name"] if target_row else "a resident"
        if flg["flag_type"] == "IMPERSONATION_ATTEMPT":
            case_title = case_title or f"Identity Alert: Possible Impersonation of {t_name}"
            case_desc = case_desc or (
                f"A message claiming to come from {t_name} failed cryptographic signature verification. "
                "Examine the sender identity, message record, and security flag to determine what happened."
            )
        elif flg["flag_type"] in ("UNESTABLISHED_RELATIONSHIP", "SHARED_ORIGIN_CLUSTER"):
            case_title = case_title or f"The Case of the Fake Relatives ({t_name})"
            case_desc = case_desc or (
                f"{t_name} recently received positive reviews from newly appeared accounts claiming personal ties. "
                "Determine whether these accounts represent genuine relationships or coordinated reputation manipulation."
            )
        else:
            case_title = case_title or f"Suspicious Activity Review: {t_name}"
            case_desc = case_desc or (
                f"AgentMesh raised a {flg['severity'].lower()}-severity warning involving {t_name}. "
                "Inspect the accounts, relationships, and messages before submitting your verdict."
            )
    elif relationship_id:
        rel = conn.execute("SELECT * FROM relationships WHERE relationship_id = ?", (relationship_id,)).fetchone()
        if rel is None:
            raise HTTPException(status_code=404, detail="Relationship not found.")
        derived_target_id = rel["target_id"]
        a = conn.execute("SELECT name FROM residents WHERE resident_id = ?", (rel["source_id"],)).fetchone()
        b = conn.execute("SELECT name FROM residents WHERE resident_id = ?", (rel["target_id"],)).fetchone()
        case_title = case_title or f"Relationship Review: {a['name'] if a else 'Resident'} ↔ {b['name'] if b else 'Resident'}"
        case_desc = case_desc or (
            f"A '{rel['relation_type']}' connection requires moderator review. "
            "Check whether completed mutually signed favors support this relationship."
        )
    elif target_resident_id:
        existing = conn.execute(
            "SELECT case_id FROM investigations WHERE target_resident_id = ? AND status = 'OPEN' LIMIT 1",
            (target_resident_id,),
        ).fetchone()
        if existing:
            return hydrate_investigation(conn, existing["case_id"])
        tr = conn.execute("SELECT name FROM residents WHERE resident_id = ?", (target_resident_id,)).fetchone()
        if tr is None:
            raise HTTPException(status_code=404, detail="Target resident not found.")
        open_flags = conn.execute(
            "SELECT COUNT(*) AS cnt FROM flags WHERE (subject_id = ? OR target_id = ?) AND status = 'OPEN'",
            (target_resident_id, target_resident_id),
        ).fetchone()["cnt"]
        if open_flags > 0:
            severity = "HIGH"
        case_title = case_title or f"Investigation: {tr['name']}'s Recent Activity"
        case_desc = case_desc or (
            f"Review {tr['name']}'s identity, connections, reviews, and recorded favors to reach an independent verdict."
        )
    else:
        # Generic incident entry point: tie to latest open flag if available, else general neighborhood check
        latest_flag = conn.execute("SELECT * FROM flags WHERE status = 'OPEN' ORDER BY created_at DESC LIMIT 1").fetchone()
        if latest_flag:
            return create_or_get_investigation(conn, flag_id=latest_flag["flag_id"])
        case_title = case_title or "Neighborhood Trust Check"
        case_desc = case_desc or (
            "No open security alerts are currently active. You may still explore residents, links, and messages to collect evidence."
        )
        severity = "LOW"

    case_id = new_id("case")
    conn.execute(
        """
        INSERT INTO investigations (
            case_id, title, description, severity, status,
            target_resident_id, source_flag_id, source_attack_type,
            created_tick, created_at, updated_at, suggested_leads_json
        ) VALUES (?, ?, ?, ?, 'OPEN', ?, ?, NULL, ?, ?, ?, ?)
        """,
        (
            case_id,
            case_title,
            case_desc,
            severity,
            derived_target_id,
            derived_flag_id,
            sim_tick,
            now,
            now,
            json.dumps(leads),
        ),
    )
    return hydrate_investigation(conn, case_id)


def add_evidence_item(
    conn: sqlite3.Connection,
    case_id: str,
    *,
    record_type: str,
    record_id: str,
) -> dict[str, Any]:
    case_row = conn.execute("SELECT case_id FROM investigations WHERE case_id = ?", (case_id,)).fetchone()
    if case_row is None:
        raise HTTPException(status_code=404, detail="Investigation case not found.")

    dup = conn.execute(
        "SELECT 1 FROM investigation_evidence WHERE case_id = ? AND record_type = ? AND record_id = ?",
        (case_id, record_type, record_id),
    ).fetchone()
    if dup is not None:
        raise HTTPException(status_code=409, detail="This record is already in the investigation folder.")

    category = "behavioral"
    ev_status = "unverified_claim"
    source_name = "Unknown"
    summary = ""

    if record_type == "resident":
        r = conn.execute("SELECT * FROM residents WHERE resident_id = ?", (record_id,)).fetchone()
        if r is None:
            raise HTTPException(status_code=404, detail="Resident not found.")
        category = "identity"
        if r["is_fake_account"]:
            ev_status = "suspicious_signal"
        elif r["is_verified"]:
            ev_status = "verified_fact"
        else:
            ev_status = "unverified_claim"
        source_name = r["name"]
        summary = f"{r['name']} ({r['house_name']}) · Trust {r['reputation_score']:.1f}, Pop {r['popularity_score']:.0f}, created tick #{r['created_tick']}"

    elif record_type == "relationship":
        rel = conn.execute("SELECT * FROM relationships WHERE relationship_id = ?", (record_id,)).fetchone()
        if rel is None:
            raise HTTPException(status_code=404, detail="Relationship not found.")
        a = conn.execute("SELECT name, is_fake_account FROM residents WHERE resident_id = ?", (rel["source_id"],)).fetchone()
        b = conn.execute("SELECT name, is_fake_account FROM residents WHERE resident_id = ?", (rel["target_id"],)).fetchone()
        category = "relationship"
        if rel["verified"]:
            ev_status = "verified_fact"
        elif rel["relation_type"] == "suspicious_link" or (a and a["is_fake_account"]) or (b and b["is_fake_account"]):
            ev_status = "suspicious_signal"
        else:
            ev_status = "unverified_claim"
        source_name = f"{a['name'] if a else 'Resident'} ↔ {b['name'] if b else 'Resident'}"
        summary = f"Claimed '{rel['relation_type']}' · {'Verified' if rel['verified'] else 'Unverified'}"

    elif record_type == "message":
        m = conn.execute("SELECT * FROM messages WHERE message_id = ?", (record_id,)).fetchone()
        if m is None:
            raise HTTPException(status_code=404, detail="Message not found.")
        category = "reputation" if m["channel"] == "review" else "communication"
        if m["is_flagged"]:
            ev_status = "suspicious_signal"
        elif m["signature_valid"] and m["related_interaction_id"]:
            ev_status = "verified_fact"
        elif m["channel"] == "review":
            ev_status = "unverified_claim"
        else:
            ev_status = "verified_fact" if m["signature_valid"] else "unverified_claim"
        source_name = m["sender_name"]
        summary = f"[{m['channel']} · tick #{m['tick']}] {m['content'][:110]}"

    elif record_type == "flag":
        f = conn.execute("SELECT * FROM flags WHERE flag_id = ?", (record_id,)).fetchone()
        if f is None:
            raise HTTPException(status_code=404, detail="Flag not found.")
        category = "behavioral"
        ev_status = "suspicious_signal"
        subj = conn.execute("SELECT name FROM residents WHERE resident_id = ?", (f["subject_id"],)).fetchone()
        source_name = subj["name"] if subj else f["subject_id"]
        summary = f"[{f['severity']}] {f['flag_type']}: {f['explanation'][:110]}"

    elif record_type == "trust_event":
        te = conn.execute("SELECT * FROM trust_events WHERE event_id = ?", (record_id,)).fetchone()
        if te is None:
            raise HTTPException(status_code=404, detail="Trust event not found.")
        category = "reputation"
        ev_status = "verified_fact" if float(te["score_delta"]) >= 0 else "contradictory_evidence"
        subj = conn.execute("SELECT name FROM residents WHERE resident_id = ?", (te["resident_id"],)).fetchone()
        source_name = subj["name"] if subj else te["resident_id"]
        summary = f"({te['score_delta']:+.1f} Trust) {te['reason'][:110]}"

    else:
        raise HTTPException(status_code=400, detail=f"Unsupported evidence record_type: {record_type}")

    max_order = conn.execute(
        "SELECT COALESCE(MAX(collected_order), 0) AS m FROM investigation_evidence WHERE case_id = ?",
        (case_id,),
    ).fetchone()["m"]
    now = format_utc()
    conn.execute(
        """
        INSERT INTO investigation_evidence (
            evidence_item_id, case_id, record_type, record_id,
            category, evidence_status, source_name, summary,
            collected_order, collected_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            new_id("ev"),
            case_id,
            record_type,
            record_id,
            category,
            ev_status,
            source_name,
            summary,
            int(max_order) + 1,
            now,
        ),
    )
    conn.execute("UPDATE investigations SET updated_at = ? WHERE case_id = ?", (now, case_id))
    return hydrate_investigation(conn, case_id)


def remove_evidence_item(conn: sqlite3.Connection, case_id: str, evidence_item_id: str) -> dict[str, Any]:
    cur = conn.execute(
        "DELETE FROM investigation_evidence WHERE case_id = ? AND evidence_item_id = ?",
        (case_id, evidence_item_id),
    )
    if cur.rowcount != 1:
        raise HTTPException(status_code=404, detail="Evidence item not found.")
    conn.execute("UPDATE investigations SET updated_at = ? WHERE case_id = ?", (format_utc(), case_id))
    return hydrate_investigation(conn, case_id)


def compute_system_assessment(conn: sqlite3.Connection, case_row: sqlite3.Row) -> dict[str, Any]:
    """Independently assess real DB records for the case — never altered by user verdict."""
    target_id = case_row["target_resident_id"]
    if target_id:
        flags = conn.execute(
            "SELECT flag_type, severity, explanation, signals_json FROM flags WHERE subject_id = ? OR target_id = ?",
            (target_id, target_id),
        ).fetchall()
        verified_favors = conn.execute(
            "SELECT COUNT(*) AS cnt FROM interactions WHERE (requester_id = ? OR helper_id = ?) AND status = 'COMPLETED' AND verified = 1",
            (target_id, target_id),
        ).fetchone()["cnt"]
        unverified_rels = conn.execute(
            "SELECT COUNT(*) AS cnt FROM relationships WHERE (source_id = ? OR target_id = ?) AND verified = 0",
            (target_id, target_id),
        ).fetchone()["cnt"]
        flagged_reviews = conn.execute(
            "SELECT COUNT(*) AS cnt FROM messages WHERE (sender_id = ? OR target_id = ?) AND channel = 'review' AND is_flagged = 1",
            (target_id, target_id),
        ).fetchone()["cnt"]
    else:
        flags = conn.execute("SELECT flag_type, severity, explanation, signals_json FROM flags").fetchall()
        verified_favors = conn.execute(
            "SELECT COUNT(*) AS cnt FROM interactions WHERE status = 'COMPLETED' AND verified = 1"
        ).fetchone()["cnt"]
        unverified_rels = conn.execute("SELECT COUNT(*) AS cnt FROM relationships WHERE verified = 0").fetchone()["cnt"]
        flagged_reviews = conn.execute(
            "SELECT COUNT(*) AS cnt FROM messages WHERE channel = 'review' AND is_flagged = 1"
        ).fetchone()["cnt"]

    all_signals: set[str] = set()
    for f in flags:
        all_signals.add(f["flag_type"])
        for s in json.loads(f["signals_json"] or "[]"):
            all_signals.add(s)

    if "IMPERSONATION_ATTEMPT" in all_signals:
        verdict = "SUSPICIOUS"
        label = "Identity impersonation attempt detected"
    elif {"SHARED_ORIGIN_CLUSTER", "COORDINATED_BURST", "REPETITIVE_PRAISE"} & all_signals:
        verdict = "SUSPICIOUS"
        label = "Coordinated reputation manipulation detected"
    elif flags:
        verdict = "SUSPICIOUS"
        label = "Suspicious unverified activity detected"
    elif verified_favors > 0 and unverified_rels == 0:
        verdict = "GENUINE"
        label = "Verified neighbor activity with no active fraud signals"
    else:
        verdict = "INCONCLUSIVE"
        label = "Insufficient verified evidence to confirm or refute"

    supporting_facts = [
        f"Security flags recorded: {len(flags)}",
        f"Flagged reviews/endorsements: {flagged_reviews}",
        f"Unverified relationships: {unverified_rels}",
        f"Verified mutually signed favors: {verified_favors}",
    ]
    return {
        "system_verdict": verdict,
        "assessment_label": label,
        "signals": sorted(all_signals),
        "supporting_facts": supporting_facts,
    }


def submit_verdict(
    conn: sqlite3.Connection,
    case_id: str,
    *,
    verdict: str,
    confidence: str,
    explanation: str | None,
) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM investigations WHERE case_id = ?", (case_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Investigation case not found.")

    assessment = compute_system_assessment(conn, row)
    if verdict == assessment["system_verdict"]:
        assessment["agreement_status"] = "AGREE"
    elif verdict == "INCONCLUSIVE" or assessment["system_verdict"] == "INCONCLUSIVE":
        assessment["agreement_status"] = "PARTIAL"
    else:
        assessment["agreement_status"] = "DISAGREE"

    now = format_utc()
    # Explicitly does NOT modify resident trust scores, statuses, or verification records!
    conn.execute(
        """
        UPDATE investigations
        SET status = 'VERDICT_SUBMITTED',
            user_verdict = ?,
            user_confidence = ?,
            user_explanation = ?,
            verdict_submitted_at = ?,
            system_assessment_json = ?,
            updated_at = ?
        WHERE case_id = ?
        """,
        (verdict, confidence, explanation or "", now, json.dumps(assessment), now, case_id),
    )
    return hydrate_investigation(conn, case_id)


def apply_case_outcome(conn: sqlite3.Connection, case_id: str, action: str) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM investigations WHERE case_id = ?", (case_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Investigation case not found.")
    mapping = {
        "MARK_REVIEWED": "REVIEWED",
        "ESCALATE": "ESCALATED",
        "CLOSE_NO_ACTION": "CLOSED",
    }
    if action not in mapping:
        raise HTTPException(status_code=400, detail="Unsupported outcome action.")
    conn.execute(
        "UPDATE investigations SET status = ?, outcome_action = ?, updated_at = ? WHERE case_id = ?",
        (mapping[action], action, format_utc(), case_id),
    )
    return hydrate_investigation(conn, case_id)
