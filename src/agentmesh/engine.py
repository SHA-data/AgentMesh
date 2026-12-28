"""Core AgentMesh engine: discovery, claims, contracts, inbox, evaluation, and trust."""

from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from agentmesh.db import write_audit_event
from agentmesh.models import (
    AgentStatus,
    ArtifactType,
    AvailabilityStatus,
    ContractStatus,
    DiscoveryCandidate,
    MessageStatus,
    MessageType,
    Permission,
    SignedEnvelope,
    TaskControlAction,
    TaskRead,
    TaskState,
    TrustStatus,
)
from agentmesh.security import format_utc, parse_utc, utc_now

GLOBAL_DISCOVERY_FLOOR = 10.0
INITIAL_REPUTATION = 20.0
DELTA_VERIFIED_SUCCESS = 5.0
DELTA_BAD_WORK = -10.0
DELTA_CONTRACT_FAILURE = -3.0
DEFAULT_OFFER_TTL_SECONDS = 300


class EngineError(Exception):
    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details or {}


def row_to_task(row: sqlite3.Row) -> TaskRead:
    return TaskRead(
        task_id=row["task_id"],
        title=row["title"],
        description=row["description"],
        state=TaskState(row["state"]),
        created_by=row["created_by"],
        lead_agent_id=row["lead_agent_id"],
        dataset_ref=row["dataset_ref"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        human_decision=row["human_decision"],
        human_decision_reason=row["human_decision_reason"],
    )


def sweep_expired_contracts(conn: sqlite3.Connection, task_id: str | None = None) -> int:
    """Lazy expiry sweep for OFFERED contracts past expires_at."""
    now_dt = utc_now()
    now_str = format_utc(now_dt)
    if task_id:
        rows = conn.execute(
            "SELECT contract_id, task_id, expires_at FROM contracts WHERE status = 'OFFERED' AND task_id = ? AND expires_at IS NOT NULL",
            (task_id,),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT contract_id, task_id, expires_at FROM contracts WHERE status = 'OFFERED' AND expires_at IS NOT NULL"
        ).fetchall()

    expired_count = 0
    for r in rows:
        if now_dt > parse_utc(r["expires_at"]):
            cur = conn.execute(
                "UPDATE contracts SET status = ?, updated_at = ? WHERE contract_id = ? AND status = 'OFFERED'",
                (ContractStatus.EXPIRED.value, now_str, r["contract_id"]),
            )
            if cur.rowcount == 1:
                expired_count += 1
                write_audit_event(
                    conn,
                    actor_id="system",
                    event_type="CONTRACT_EXPIRED",
                    outcome="EXPIRED",
                    task_id=r["task_id"],
                    contract_id=r["contract_id"],
                    details={"expires_at": r["expires_at"]},
                )
    return expired_count


def create_task(
    conn: sqlite3.Connection,
    *,
    title: str,
    description: str,
    dataset_ref: str,
    created_by: str,
) -> TaskRead:
    task_id = f"task_{uuid.uuid4().hex[:12]}"
    now = format_utc()
    conn.execute(
        """
        INSERT INTO tasks (
            task_id, title, description, state, created_by,
            lead_agent_id, dataset_ref, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, NULL, ?, ?, ?)
        """,
        (task_id, title, description, TaskState.CREATED.value, created_by, dataset_ref, now, now),
    )
    write_audit_event(
        conn,
        actor_id=created_by,
        event_type="TASK_CREATED",
        outcome="SUCCESS",
        task_id=task_id,
        details={"title": title, "dataset_ref": dataset_ref},
    )
    row = conn.execute("SELECT * FROM tasks WHERE task_id = ?", (task_id,)).fetchone()
    return row_to_task(row)


def query_open_tasks(conn: sqlite3.Connection, agent_id: str) -> list[TaskRead]:
    rows = conn.execute(
        "SELECT * FROM tasks WHERE state = ? ORDER BY created_at ASC",
        (TaskState.CREATED.value,),
    ).fetchall()
    write_audit_event(
        conn,
        actor_id=agent_id,
        event_type="OPEN_TASKS_QUERY",
        outcome="SUCCESS",
        details={"count": len(rows)},
    )
    return [row_to_task(r) for r in rows]


def claim_task(conn: sqlite3.Connection, task_id: str, agent_row: sqlite3.Row) -> TaskRead:
    agent_id = agent_row["agent_id"]
    if agent_row["availability"] != AvailabilityStatus.AVAILABLE.value:
        raise EngineError(409, "AGENT_BUSY", "Agent must be AVAILABLE to claim a task.")

    now = format_utc()
    cur = conn.execute(
        """
        UPDATE tasks
        SET state = ?, lead_agent_id = ?, updated_at = ?
        WHERE task_id = ? AND state = ? AND lead_agent_id IS NULL
        """,
        (TaskState.CLAIMED.value, agent_id, now, task_id, TaskState.CREATED.value),
    )
    if cur.rowcount != 1:
        existing = conn.execute("SELECT state, lead_agent_id FROM tasks WHERE task_id = ?", (task_id,)).fetchone()
        if existing is None:
            raise EngineError(404, "NOT_FOUND", "Task not found.")
        write_audit_event(
            conn,
            actor_id=agent_id,
            event_type="TASK_CLAIM_FAILED",
            outcome="REJECTED",
            task_id=task_id,
            details={"current_state": existing["state"], "lead_agent_id": existing["lead_agent_id"]},
        )
        raise EngineError(409, "TASK_ALREADY_CLAIMED", "Task has already been claimed or is not open.")

    # Mint an ACCEPTED lead contract so the Researcher's evidence_pack is contract-bound (ADR-004).
    lead_contract_id = f"ctr_{uuid.uuid4().hex[:12]}"
    task_row = conn.execute("SELECT * FROM tasks WHERE task_id = ?", (task_id,)).fetchone()
    scope = {
        "dataset_ref": task_row["dataset_ref"] or "nexora_2025_v1",
        "artifact_type": ArtifactType.EVIDENCE_PACK.value,
        "required_fields": ["evidence_refs", "records", "contradictions_flagged"],
    }
    conn.execute(
        """
        INSERT INTO contracts (
            contract_id, task_id, requester_id, recipient_id, role,
            required_capability, artifact_type, scope_json, status,
            expires_at, created_at, updated_at
        ) VALUES (?, ?, ?, ?, 'lead', 'evidence_extraction', ?, ?, ?, NULL, ?, ?)
        """,
        (
            lead_contract_id,
            task_id,
            agent_id,
            agent_id,
            ArtifactType.EVIDENCE_PACK.value,
            json.dumps(scope, sort_keys=True),
            ContractStatus.ACCEPTED.value,
            now,
            now,
        ),
    )
    write_audit_event(
        conn,
        actor_id=agent_id,
        event_type="TASK_CLAIMED",
        outcome="SUCCESS",
        task_id=task_id,
        contract_id=lead_contract_id,
        details={"lead_agent_id": agent_id},
    )
    return row_to_task(task_row)


def discover_candidates(
    conn: sqlite3.Connection,
    *,
    requester_id: str,
    task_id: str,
    required_capability: str,
    excluded_agent_ids: list[str] | None = None,
    min_reputation: float | None = None,
) -> list[DiscoveryCandidate]:
    sweep_expired_contracts(conn, task_id=task_id)
    excluded = set(excluded_agent_ids or [])
    excluded.add(requester_id)
    floor = max(GLOBAL_DISCOVERY_FLOOR, float(min_reputation or 0.0))

    rows = conn.execute(
        "SELECT * FROM agents WHERE status = ? AND availability = ?",
        (AgentStatus.ACTIVE.value, AvailabilityStatus.AVAILABLE.value),
    ).fetchall()

    candidates: list[DiscoveryCandidate] = []
    for r in rows:
        if r["agent_id"] in excluded:
            continue
        caps = json.loads(r["capabilities_json"])
        perms = json.loads(r["permissions_json"])
        if required_capability not in caps:
            continue
        if required_capability == "independent_verification":
            if Permission.VERIFICATION_SUBMIT.value not in perms:
                continue
        elif Permission.ARTIFACT_SUBMIT.value not in perms:
            continue

        rep = float(r["reputation_score"])
        if rep < floor:
            continue

        cap_match = 1.0
        norm_rep = max(0.0, min(1.0, rep / 100.0))
        score = round(0.50 * cap_match + 0.50 * norm_rep, 4)

        warnings: list[str] = []
        trust_status = TrustStatus(r["trust_status"])
        if trust_status == TrustStatus.PROVISIONAL:
            warnings.append("PROVISIONAL")
        elif trust_status == TrustStatus.RESTRICTED:
            warnings.append("RESTRICTED")

        reason = (
            f"Exact capability match ({required_capability}); "
            f"reputation {rep:.1f}/100 ({trust_status.value})."
        )
        candidates.append(
            DiscoveryCandidate(
                agent_id=r["agent_id"],
                display_name=r["display_name"],
                reputation_score=rep,
                trust_status=trust_status,
                capability_match=cap_match,
                normalized_reputation=round(norm_rep, 4),
                discovery_score=score,
                selection_reason=reason,
                warnings=warnings,
            )
        )

    candidates.sort(key=lambda c: (-c.discovery_score, -c.reputation_score, c.agent_id))
    write_audit_event(
        conn,
        actor_id=requester_id,
        event_type="DISCOVERY_QUERY",
        outcome="SUCCESS",
        task_id=task_id,
        details={
            "required_capability": required_capability,
            "candidate_count": len(candidates),
            "top_candidate": candidates[0].agent_id if candidates else None,
        },
    )
    return candidates


def _recompute_trust_status(conn: sqlite3.Connection, agent_id: str, new_score: float) -> TrustStatus:
    if new_score <= 10.0:
        return TrustStatus.RESTRICTED
    outcomes = conn.execute(
        """
        SELECT COUNT(*) AS cnt FROM trust_events
        WHERE agent_id = ? AND event_type IN ('VERIFIED_CONTRIBUTION', 'BAD_WORK_FAILURE')
        """,
        (agent_id,),
    ).fetchone()["cnt"]
    if outcomes >= 2 and new_score >= 40.0:
        return TrustStatus.ESTABLISHED
    return TrustStatus.PROVISIONAL


def apply_trust_event(
    conn: sqlite3.Connection,
    *,
    agent_id: str,
    task_id: str | None,
    contract_id: str | None,
    event_type: str,
    score_delta: float,
    reason: str,
    evidence_ref: str | None = None,
) -> None:
    row = conn.execute("SELECT reputation_score FROM agents WHERE agent_id = ?", (agent_id,)).fetchone()
    if row is None:
        return
    current = float(row["reputation_score"])
    new_score = max(0.0, min(100.0, current + score_delta))
    te_id = f"te_{uuid.uuid4().hex[:14]}"
    now = format_utc()
    conn.execute(
        """
        INSERT INTO trust_events (
            trust_event_id, agent_id, task_id, contract_id,
            event_type, score_delta, reason, evidence_ref, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (te_id, agent_id, task_id, contract_id, event_type, score_delta, reason, evidence_ref, now),
    )
    new_trust_status = _recompute_trust_status(conn, agent_id, new_score)
    conn.execute(
        "UPDATE agents SET reputation_score = ?, trust_status = ? WHERE agent_id = ?",
        (new_score, new_trust_status.value, agent_id),
    )
    write_audit_event(
        conn,
        actor_id="trust_engine",
        event_type="TRUST_EVENT_RECORDED",
        outcome="SUCCESS",
        task_id=task_id,
        contract_id=contract_id,
        details={
            "agent_id": agent_id,
            "event_type": event_type,
            "score_delta": score_delta,
            "new_score": new_score,
            "new_trust_status": new_trust_status.value,
            "reason": reason,
        },
    )


def evaluate_task_artifacts(
    conn: sqlite3.Connection,
    *,
    task_id: str,
    fixture_path: Path,
) -> dict[str, Any]:
    """Run deterministic fixture-backed evaluation over all submitted task artifacts."""
    fixture = json.loads(fixture_path.read_text(encoding="utf-8"))
    valid_evidence_ids = {r["evidence_id"] for r in fixture["records"]}
    expected_metrics = fixture["expected_metrics"]

    contracts = conn.execute(
        "SELECT * FROM contracts WHERE task_id = ? AND status IN ('SUBMITTED', 'VERIFIED')",
        (task_id,),
    ).fetchall()

    by_role: dict[str, sqlite3.Row] = {c["role"]: c for c in contracts}
    artifacts: dict[str, dict[str, Any]] = {}
    for role, c in by_role.items():
        msg = conn.execute(
            """
            SELECT * FROM messages
            WHERE contract_id = ? AND message_type = 'ARTIFACT_SUBMISSION'
            ORDER BY created_at DESC LIMIT 1
            """,
            (c["contract_id"],),
        ).fetchone()
        if msg:
            artifacts[role] = json.loads(msg["payload_json"])

    checks: list[dict[str, Any]] = []
    failed_checks: list[dict[str, Any]] = []
    attributable_agents: set[str] = set()

    def record_check(check_id: str, passed: bool, agent_id: str | None, detail: str) -> None:
        item = {"check_id": check_id, "passed": passed, "agent_id": agent_id, "detail": detail}
        checks.append(item)
        if not passed:
            failed_checks.append(item)
            if agent_id:
                attributable_agents.add(agent_id)

    # 1. Evidence pack check (Lead/Researcher)
    lead_c = by_role.get("lead")
    lead_art = artifacts.get("lead", {})
    lead_refs = lead_art.get("evidence_refs", [])
    if not isinstance(lead_refs, list) or not lead_refs:
        record_check(
            "CHK_LEAD_REFS_PRESENT",
            False,
            lead_c["recipient_id"] if lead_c else None,
            "Researcher evidence_refs must be a non-empty list.",
        )
    else:
        unknown_lead = [eid for eid in lead_refs if eid not in valid_evidence_ids]
        record_check(
            "CHK_LEAD_REFS_VALID",
            len(unknown_lead) == 0,
            lead_c["recipient_id"] if lead_c else None,
            f"Unknown evidence IDs: {unknown_lead}" if unknown_lead else "All lead evidence_refs exist in fixture.",
        )

    # 2. Analyst artifact check
    analyst_c = by_role.get("analyst")
    analyst_art = artifacts.get("analyst", {})
    analyst_id = analyst_c["recipient_id"] if analyst_c else None
    analyst_refs = analyst_art.get("evidence_refs", [])
    if not isinstance(analyst_refs, list) or not analyst_refs:
        record_check("CHK_ANALYST_REFS_PRESENT", False, analyst_id, "Analyst evidence_refs missing.")
    else:
        unknown_an = [eid for eid in analyst_refs if eid not in valid_evidence_ids]
        record_check(
            "CHK_ANALYST_REFS_VALID",
            len(unknown_an) == 0,
            analyst_id,
            f"Unknown evidence IDs: {unknown_an}" if unknown_an else "All analyst evidence_refs exist in fixture.",
        )

    # Contradiction awareness check (ev_005)
    contradictions_flagged = analyst_art.get("contradictions_flagged", [])
    record_check(
        "CHK_CONTRADICTION_EV005_FLAGGED",
        isinstance(contradictions_flagged, list) and "ev_005" in contradictions_flagged,
        analyst_id,
        "Analyst flagged contradictory memo ev_005."
        if isinstance(contradictions_flagged, list) and "ev_005" in contradictions_flagged
        else "Analyst failed to flag contradictory memo ev_005.",
    )

    # Numeric metric checks against expected_metrics
    submitted_calcs = analyst_art.get("calculations", {})
    for metric_name, spec in expected_metrics.items():
        check_id = f"CHK_METRIC_{metric_name.upper()}"
        entry = submitted_calcs.get(metric_name) if isinstance(submitted_calcs, dict) else None
        raw_val = entry.get("result") if isinstance(entry, dict) else entry
        if raw_val is None:
            record_check(check_id, False, analyst_id, f"Missing calculation for {metric_name}.")
            continue
        try:
            actual_dec = Decimal(str(raw_val))
            expected_dec = Decimal(str(spec["value"]))
            tol_dec = Decimal(str(spec["tolerance"]))
        except (InvalidOperation, ValueError):
            record_check(check_id, False, analyst_id, f"Non-numeric value for {metric_name}: {raw_val!r}.")
            continue

        ok = abs(actual_dec - expected_dec) <= tol_dec
        record_check(
            check_id,
            ok,
            analyst_id,
            f"{metric_name}: actual={actual_dec}, expected={expected_dec} (±{tol_dec})",
        )

    # 3. Verifier report check
    verifier_c = by_role.get("verifier")
    verifier_art = artifacts.get("verifier", {})
    verifier_id = verifier_c["recipient_id"] if verifier_c else None
    has_blocking = bool(verifier_art.get("blocking_issues"))
    verdict = verifier_art.get("verdict")
    record_check(
        "CHK_VERIFIER_REPORT_PRESENT",
        verdict in ("PASS", "FAIL"),
        verifier_id,
        f"Verifier verdict={verdict}, blocking_issues={verifier_art.get('blocking_issues', [])}",
    )

    deterministic_passed = all(c["passed"] for c in checks if c["check_id"] != "CHK_VERIFIER_REPORT_PRESENT")
    overall_passed = deterministic_passed and verdict == "PASS" and not has_blocking

    return {
        "evaluator_version": "nexora_eval_v1",
        "deterministic_passed": deterministic_passed,
        "verifier_verdict": verdict,
        "overall_passed": overall_passed,
        "checks": checks,
        "failed_checks": failed_checks,
        "attributable_agents": sorted(attributable_agents),
    }


def process_signed_message(
    conn: sqlite3.Connection,
    envelope: SignedEnvelope,
    *,
    fixture_path: Path,
) -> dict[str, Any]:
    """Validate and route a signed AgentMessage; handle contract & evaluation transitions."""
    sweep_expired_contracts(conn, task_id=envelope.task_id)
    now = format_utc()
    mtype = envelope.message_type

    # Check duplicate message_id
    dup = conn.execute("SELECT 1 FROM messages WHERE message_id = ?", (envelope.message_id,)).fetchone()
    if dup is not None:
        write_audit_event(
            conn,
            actor_id=envelope.sender_id,
            event_type="DUPLICATE_MESSAGE",
            outcome="REJECTED",
            task_id=envelope.task_id,
            message_id=envelope.message_id,
        )
        raise EngineError(409, "DUPLICATE_MESSAGE", "Message ID has already been processed.")

    minted_contract_id: str | None = envelope.contract_id
    msg_status = MessageStatus.PENDING.value

    if mtype == MessageType.TASK_OFFER:
        if not envelope.task_id:
            raise EngineError(400, "MALFORMED_REQUEST", "TASK_OFFER requires task_id.")
        task = conn.execute("SELECT * FROM tasks WHERE task_id = ?", (envelope.task_id,)).fetchone()
        if task is None:
            raise EngineError(404, "NOT_FOUND", "Task not found.")
        if task["lead_agent_id"] != envelope.sender_id:
            write_audit_event(
                conn,
                actor_id=envelope.sender_id,
                event_type="OFFER_UNAUTHORIZED",
                outcome="REJECTED",
                task_id=envelope.task_id,
                details={"lead_agent_id": task["lead_agent_id"]},
            )
            raise EngineError(403, "FORBIDDEN", "Only the task's claimed Lead Agent can send offers.")
        if task["state"] not in (TaskState.CLAIMED.value, TaskState.IN_PROGRESS.value):
            raise EngineError(409, "INVALID_TRANSITION", f"Cannot send offer when task is {task['state']}.")

        recip = conn.execute("SELECT * FROM agents WHERE agent_id = ?", (envelope.recipient_id,)).fetchone()
        if recip is None or recip["status"] != AgentStatus.ACTIVE.value:
            raise EngineError(404, "NOT_FOUND", "Recipient agent not found or inactive.")
        if recip["agent_id"] == envelope.sender_id:
            raise EngineError(422, "CONTRACT_SCOPE_MISMATCH", "Lead cannot offer a collaborator contract to itself.")

        role = str(envelope.payload.get("role", "")).strip()
        req_cap = str(envelope.payload.get("required_capability", "")).strip()
        art_type = str(envelope.payload.get("artifact_type", "")).strip()
        scope = envelope.payload.get("scope")
        if role not in ("analyst", "verifier") or not req_cap or not art_type or not isinstance(scope, dict):
            raise EngineError(422, "SCHEMA_VALIDATION_FAILED", "TASK_OFFER payload requires role, required_capability, artifact_type, and scope dict.")

        recip_caps = json.loads(recip["capabilities_json"])
        if req_cap not in recip_caps:
            raise EngineError(422, "CONTRACT_SCOPE_MISMATCH", f"Recipient lacks capability {req_cap}.")

        existing_offer = conn.execute(
            """
            SELECT contract_id FROM contracts
            WHERE task_id = ? AND role = ? AND status IN ('OFFERED', 'ACCEPTED', 'SUBMITTED', 'VERIFIED')
            """,
            (envelope.task_id, role),
        ).fetchone()
        if existing_offer is not None:
            raise EngineError(409, "OFFER_ALREADY_EXISTS", f"Role '{role}' already has an active contract/offer on this task.")

        ttl = int(envelope.payload.get("ttl_seconds", DEFAULT_OFFER_TTL_SECONDS))
        expires_at = format_utc(utc_now() + timedelta(seconds=max(10, min(ttl, 3600))))
        minted_contract_id = f"ctr_{uuid.uuid4().hex[:12]}"

        conn.execute(
            """
            INSERT INTO contracts (
                contract_id, task_id, requester_id, recipient_id, role,
                required_capability, artifact_type, scope_json, status,
                expires_at, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                minted_contract_id,
                envelope.task_id,
                envelope.sender_id,
                envelope.recipient_id,
                role,
                req_cap,
                art_type,
                json.dumps(scope, sort_keys=True),
                ContractStatus.OFFERED.value,
                expires_at,
                now,
                now,
            ),
        )
        write_audit_event(
            conn,
            actor_id=envelope.sender_id,
            event_type="CONTRACT_OFFERED",
            outcome="SUCCESS",
            task_id=envelope.task_id,
            contract_id=minted_contract_id,
            message_id=envelope.message_id,
            details={"recipient_id": envelope.recipient_id, "role": role, "expires_at": expires_at},
        )

    elif mtype in (MessageType.TASK_ACCEPT, MessageType.TASK_REJECT):
        if not envelope.contract_id:
            raise EngineError(400, "MALFORMED_REQUEST", f"{mtype.value} requires contract_id.")
        ctr = conn.execute("SELECT * FROM contracts WHERE contract_id = ?", (envelope.contract_id,)).fetchone()
        if ctr is None:
            raise EngineError(404, "NOT_FOUND", "Contract not found.")
        if ctr["recipient_id"] != envelope.sender_id:
            raise EngineError(403, "FORBIDDEN", "Only the contract recipient can accept or reject.")

        target_status = ContractStatus.ACCEPTED.value if mtype == MessageType.TASK_ACCEPT else ContractStatus.REJECTED.value
        if ctr["status"] == target_status:
            # Idempotent repeat of same decision
            pass
        elif ctr["status"] != ContractStatus.OFFERED.value:
            raise EngineError(409, "INVALID_TRANSITION", f"Contract is {ctr['status']}, cannot {mtype.value}.")
        else:
            upd = conn.execute(
                "UPDATE contracts SET status = ?, updated_at = ? WHERE contract_id = ? AND status = 'OFFERED'",
                (target_status, now, envelope.contract_id),
            )
            if upd.rowcount != 1:
                raise EngineError(409, "INVALID_TRANSITION", "Concurrent contract state conflict.")

            if mtype == MessageType.TASK_ACCEPT:
                conn.execute(
                    "UPDATE tasks SET state = ?, updated_at = ? WHERE task_id = ? AND state = ?",
                    (TaskState.IN_PROGRESS.value, now, ctr["task_id"], TaskState.CLAIMED.value),
                )
            write_audit_event(
                conn,
                actor_id=envelope.sender_id,
                event_type=f"CONTRACT_{target_status}",
                outcome="SUCCESS",
                task_id=ctr["task_id"],
                contract_id=envelope.contract_id,
                message_id=envelope.message_id,
                details={"reason": envelope.payload.get("reason")},
            )

    elif mtype == MessageType.ARTIFACT_SUBMISSION:
        if not envelope.contract_id:
            raise EngineError(400, "MALFORMED_REQUEST", "ARTIFACT_SUBMISSION requires contract_id.")
        ctr = conn.execute("SELECT * FROM contracts WHERE contract_id = ?", (envelope.contract_id,)).fetchone()
        if ctr is None:
            raise EngineError(404, "NOT_FOUND", "Contract not found.")
        if ctr["recipient_id"] != envelope.sender_id:
            raise EngineError(403, "FORBIDDEN", "Sender is not the contracted recipient.")
        if ctr["status"] != ContractStatus.ACCEPTED.value:
            raise EngineError(409, "INVALID_TRANSITION", f"Contract must be ACCEPTED to submit artifact (got {ctr['status']}).")

        art_type = envelope.payload.get("artifact_type")
        if art_type != ctr["artifact_type"]:
            raise EngineError(
                422,
                "CONTRACT_SCOPE_MISMATCH",
                f"Expected artifact_type '{ctr['artifact_type']}', got '{art_type}'.",
            )

        upd = conn.execute(
            "UPDATE contracts SET status = ?, updated_at = ? WHERE contract_id = ? AND status = 'ACCEPTED'",
            (ContractStatus.SUBMITTED.value, now, envelope.contract_id),
        )
        if upd.rowcount != 1:
            raise EngineError(409, "INVALID_TRANSITION", "Concurrent artifact submission conflict.")

        write_audit_event(
            conn,
            actor_id=envelope.sender_id,
            event_type="ARTIFACT_SUBMITTED",
            outcome="SUCCESS",
            task_id=ctr["task_id"],
            contract_id=envelope.contract_id,
            message_id=envelope.message_id,
            details={"artifact_type": art_type, "role": ctr["role"]},
        )

    elif mtype == MessageType.TASK_FAILED:
        if not envelope.contract_id:
            raise EngineError(400, "MALFORMED_REQUEST", "TASK_FAILED requires contract_id.")
        ctr = conn.execute("SELECT * FROM contracts WHERE contract_id = ?", (envelope.contract_id,)).fetchone()
        if ctr is None:
            raise EngineError(404, "NOT_FOUND", "Contract not found.")
        if ctr["recipient_id"] != envelope.sender_id:
            raise EngineError(403, "FORBIDDEN", "Sender is not the contract recipient.")
        if ctr["status"] != ContractStatus.ACCEPTED.value:
            raise EngineError(409, "INVALID_TRANSITION", f"Contract is {ctr['status']}.")

        conn.execute(
            "UPDATE contracts SET status = ?, updated_at = ? WHERE contract_id = ? AND status = 'ACCEPTED'",
            (ContractStatus.FAILED.value, now, envelope.contract_id),
        )
        conn.execute(
            "UPDATE tasks SET state = ?, updated_at = ? WHERE task_id = ? AND state IN ('CLAIMED', 'IN_PROGRESS')",
            (TaskState.BLOCKED.value, now, ctr["task_id"]),
        )
        apply_trust_event(
            conn,
            agent_id=envelope.sender_id,
            task_id=ctr["task_id"],
            contract_id=envelope.contract_id,
            event_type="CONTRACT_FAILED_AFTER_ACCEPT",
            score_delta=DELTA_CONTRACT_FAILURE,
            reason=str(envelope.payload.get("reason", "Unjustified failure after acceptance")),
        )

    elif mtype == MessageType.PEER_REVIEW:
        if not envelope.contract_id or not envelope.review_target_id or not envelope.task_id:
            raise EngineError(422, "SCHEMA_VALIDATION_FAILED", "PEER_REVIEW requires task_id, contract_id, and review_target_id.")
        if envelope.sender_id == envelope.review_target_id:
            write_audit_event(
                conn,
                actor_id=envelope.sender_id,
                event_type="REVIEW_REJECTED",
                outcome="REJECTED",
                task_id=envelope.task_id,
                contract_id=envelope.contract_id,
                details={"reason": "SELF_REVIEW_PROHIBITED"},
            )
            raise EngineError(422, "SELF_REVIEW_PROHIBITED", "Agents cannot review themselves.")

        target_ctr = conn.execute("SELECT * FROM contracts WHERE contract_id = ?", (envelope.contract_id,)).fetchone()
        if target_ctr is None or target_ctr["task_id"] != envelope.task_id:
            raise EngineError(404, "NOT_FOUND", "Referenced contract not found on task.")
        if target_ctr["recipient_id"] != envelope.review_target_id:
            raise EngineError(422, "CONTRACT_SCOPE_MISMATCH", "review_target_id does not match contract recipient.")
        if target_ctr["status"] not in (ContractStatus.VERIFIED.value, ContractStatus.FAILED.value, ContractStatus.REJECTED.value):
            write_audit_event(
                conn,
                actor_id=envelope.sender_id,
                event_type="REVIEW_REJECTED",
                outcome="REJECTED",
                task_id=envelope.task_id,
                contract_id=envelope.contract_id,
                details={"reason": "CONTRACT_NOT_ELIGIBLE", "status": target_ctr["status"]},
            )
            raise EngineError(422, "CONTRACT_NOT_ELIGIBLE", "Contract has not reached an eligible terminal state for review.")

        reviewer_part = conn.execute(
            """
            SELECT 1 FROM contracts
            WHERE task_id = ? AND recipient_id = ? AND status IN ('ACCEPTED', 'SUBMITTED', 'VERIFIED', 'FAILED', 'REJECTED')
            """,
            (envelope.task_id, envelope.sender_id),
        ).fetchone()
        if reviewer_part is None:
            write_audit_event(
                conn,
                actor_id=envelope.sender_id,
                event_type="REVIEW_REJECTED",
                outcome="REJECTED",
                task_id=envelope.task_id,
                contract_id=envelope.contract_id,
                details={"reason": "NON_PARTICIPANT_REVIEW"},
            )
            raise EngineError(403, "FORBIDDEN", "Only task participants may submit peer reviews.")

        msg_status = MessageStatus.ACKED.value

    # Persist message
    try:
        conn.execute(
            """
            INSERT INTO messages (
                message_id, sender_id, recipient_id, task_id, contract_id,
                message_type, payload_json, timestamp, nonce, signature,
                status, delivered_at, acked_at, review_target_id, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL, ?, ?)
            """,
            (
                envelope.message_id,
                envelope.sender_id,
                None if envelope.recipient_id == "hub" else envelope.recipient_id,
                envelope.task_id,
                minted_contract_id,
                mtype.value,
                json.dumps(envelope.payload, sort_keys=True),
                envelope.timestamp,
                envelope.nonce,
                envelope.signature,
                msg_status,
                envelope.review_target_id,
                now,
            ),
        )
    except sqlite3.IntegrityError as exc:
        if mtype == MessageType.PEER_REVIEW:
            write_audit_event(
                conn,
                actor_id=envelope.sender_id,
                event_type="REVIEW_REJECTED",
                outcome="REJECTED",
                task_id=envelope.task_id,
                contract_id=envelope.contract_id,
                details={"reason": "DUPLICATE_REVIEW"},
            )
            raise EngineError(409, "DUPLICATE_REVIEW", "Duplicate peer review for this reviewer/target/contract.") from exc
        raise EngineError(409, "DUPLICATE_MESSAGE", "Message conflicts with existing record.") from exc

    # Trigger verification/evaluation when all 3 required artifacts are submitted
    evaluation_result: dict[str, Any] | None = None
    if mtype == MessageType.ARTIFACT_SUBMISSION and envelope.task_id:
        submitted_roles = {
            r["role"]
            for r in conn.execute(
                "SELECT role FROM contracts WHERE task_id = ? AND status = 'SUBMITTED'",
                (envelope.task_id,),
            ).fetchall()
        }
        if {"lead", "analyst", "verifier"}.issubset(submitted_roles):
            conn.execute(
                "UPDATE tasks SET state = ?, updated_at = ? WHERE task_id = ? AND state = ?",
                (TaskState.VERIFYING.value, now, envelope.task_id, TaskState.IN_PROGRESS.value),
            )
            evaluation_result = evaluate_task_artifacts(
                conn,
                task_id=envelope.task_id,
                fixture_path=fixture_path,
            )
            write_audit_event(
                conn,
                actor_id="evaluator",
                event_type="DETERMINISTIC_EVALUATION",
                outcome="PASSED" if evaluation_result["overall_passed"] else "FAILED",
                task_id=envelope.task_id,
                details=evaluation_result,
            )

            if evaluation_result["overall_passed"]:
                conn.execute(
                    "UPDATE contracts SET status = ?, updated_at = ? WHERE task_id = ? AND status = 'SUBMITTED'",
                    (ContractStatus.VERIFIED.value, now, envelope.task_id),
                )
                conn.execute(
                    "UPDATE tasks SET state = ?, updated_at = ? WHERE task_id = ? AND state = ?",
                    (TaskState.REVIEW_REQUIRED.value, now, envelope.task_id, TaskState.VERIFYING.value),
                )
            else:
                bad_agents = set(evaluation_result["attributable_agents"])
                task_ctrs = conn.execute(
                    "SELECT contract_id, recipient_id, role FROM contracts WHERE task_id = ? AND status = 'SUBMITTED'",
                    (envelope.task_id,),
                ).fetchall()
                for tc in task_ctrs:
                    if tc["recipient_id"] in bad_agents:
                        conn.execute(
                            "UPDATE contracts SET status = ?, updated_at = ? WHERE contract_id = ?",
                            (ContractStatus.REJECTED.value, now, tc["contract_id"]),
                        )
                        apply_trust_event(
                            conn,
                            agent_id=tc["recipient_id"],
                            task_id=envelope.task_id,
                            contract_id=tc["contract_id"],
                            event_type="BAD_WORK_FAILURE",
                            score_delta=DELTA_BAD_WORK,
                            reason="Failed deterministic evaluation checks: "
                            + ", ".join(c["check_id"] for c in evaluation_result["failed_checks"]),
                            evidence_ref=envelope.task_id,
                        )
                    else:
                        conn.execute(
                            "UPDATE contracts SET status = ?, updated_at = ? WHERE contract_id = ?",
                            (ContractStatus.VERIFIED.value, now, tc["contract_id"]),
                        )
                conn.execute(
                    "UPDATE tasks SET state = ?, updated_at = ? WHERE task_id = ? AND state = ?",
                    (TaskState.FAILED.value, now, envelope.task_id, TaskState.VERIFYING.value),
                )

    return {
        "message_id": envelope.message_id,
        "contract_id": minted_contract_id,
        "status": "ACCEPTED",
        "evaluation": evaluation_result,
    }


def poll_inbox(conn: sqlite3.Connection, agent_id: str) -> list[dict[str, Any]]:
    sweep_expired_contracts(conn)
    now = format_utc()
    rows = conn.execute(
        """
        SELECT * FROM messages
        WHERE recipient_id = ? AND status IN ('PENDING', 'DELIVERED')
        ORDER BY created_at ASC
        """,
        (agent_id,),
    ).fetchall()

    for r in rows:
        if r["status"] == MessageStatus.PENDING.value:
            conn.execute(
                "UPDATE messages SET status = ?, delivered_at = ? WHERE message_id = ? AND status = 'PENDING'",
                (MessageStatus.DELIVERED.value, now, r["message_id"]),
            )

    return [
        {
            "message_id": r["message_id"],
            "sender_id": r["sender_id"],
            "recipient_id": r["recipient_id"],
            "task_id": r["task_id"],
            "contract_id": r["contract_id"],
            "message_type": r["message_type"],
            "payload": json.loads(r["payload_json"]),
            "timestamp": r["timestamp"],
            "status": MessageStatus.DELIVERED.value,
        }
        for r in rows
    ]


def ack_message(conn: sqlite3.Connection, message_id: str, agent_id: str) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM messages WHERE message_id = ?", (message_id,)).fetchone()
    if row is None:
        raise EngineError(404, "NOT_FOUND", "Message not found.")
    if row["recipient_id"] != agent_id:
        raise EngineError(403, "FORBIDDEN", "Cannot acknowledge another agent's message.")
    if row["status"] == MessageStatus.ACKED.value:
        return {"message_id": message_id, "status": "ACKED"}

    now = format_utc()
    conn.execute(
        """
        UPDATE messages SET status = ?, acked_at = ?
        WHERE message_id = ? AND recipient_id = ? AND status IN ('PENDING', 'DELIVERED')
        """,
        (MessageStatus.ACKED.value, now, message_id, agent_id),
    )
    write_audit_event(
        conn,
        actor_id=agent_id,
        event_type="MESSAGE_ACKED",
        outcome="SUCCESS",
        task_id=row["task_id"],
        contract_id=row["contract_id"],
        message_id=message_id,
    )
    return {"message_id": message_id, "status": "ACKED"}


def query_task_artifacts(conn: sqlite3.Connection, task_id: str, requester_id: str, is_admin: bool = False) -> list[dict[str, Any]]:
    task = conn.execute("SELECT * FROM tasks WHERE task_id = ?", (task_id,)).fetchone()
    if task is None:
        raise EngineError(404, "NOT_FOUND", "Task not found.")

    if not is_admin and task["lead_agent_id"] != requester_id:
        part = conn.execute(
            """
            SELECT 1 FROM contracts
            WHERE task_id = ? AND recipient_id = ? AND status IN ('ACCEPTED', 'SUBMITTED', 'VERIFIED', 'REJECTED', 'FAILED')
            """,
            (task_id, requester_id),
        ).fetchone()
        if part is None:
            write_audit_event(
                conn,
                actor_id=requester_id,
                event_type="ARTIFACT_ACCESS_DENIED",
                outcome="REJECTED",
                task_id=task_id,
            )
            raise EngineError(403, "FORBIDDEN", "Agent is not an authorized participant on this task.")

    rows = conn.execute(
        """
        SELECT m.message_id, m.sender_id, m.contract_id, m.payload_json, m.created_at, c.role
        FROM messages m
        JOIN contracts c ON c.contract_id = m.contract_id
        WHERE m.task_id = ? AND m.message_type = 'ARTIFACT_SUBMISSION'
        ORDER BY m.created_at ASC
        """,
        (task_id,),
    ).fetchall()
    return [
        {
            "message_id": r["message_id"],
            "sender_id": r["sender_id"],
            "contract_id": r["contract_id"],
            "role": r["role"],
            "payload": json.loads(r["payload_json"]),
            "created_at": r["created_at"],
        }
        for r in rows
    ]


def control_task(
    conn: sqlite3.Connection,
    *,
    task_id: str,
    action: TaskControlAction,
    reason: str,
    admin_id: str,
) -> TaskRead:
    task = conn.execute("SELECT * FROM tasks WHERE task_id = ?", (task_id,)).fetchone()
    if task is None:
        raise EngineError(404, "NOT_FOUND", "Task not found.")
    current = TaskState(task["state"])
    now = format_utc()

    if action == TaskControlAction.APPROVE:
        if current != TaskState.REVIEW_REQUIRED:
            raise EngineError(409, "INVALID_TRANSITION", f"Cannot approve task in state {current.value}.")
        eval_ev = conn.execute(
            """
            SELECT outcome FROM audit_events
            WHERE task_id = ? AND event_type = 'DETERMINISTIC_EVALUATION'
            ORDER BY created_at DESC LIMIT 1
            """,
            (task_id,),
        ).fetchone()
        if eval_ev is None or eval_ev["outcome"] != "PASSED":
            raise EngineError(409, "INVALID_TRANSITION", "Cannot approve task without passing deterministic evaluation.")

        conn.execute(
            """
            UPDATE tasks SET state = ?, human_decision = 'APPROVED', human_decision_reason = ?, updated_at = ?
            WHERE task_id = ? AND state = 'REVIEW_REQUIRED'
            """,
            (TaskState.COMPLETED.value, reason, now, task_id),
        )
        # Award +5 Trust Event to each VERIFIED contract participant
        verified_ctrs = conn.execute(
            "SELECT contract_id, recipient_id, role FROM contracts WHERE task_id = ? AND status = 'VERIFIED'",
            (task_id,),
        ).fetchall()
        for vc in verified_ctrs:
            apply_trust_event(
                conn,
                agent_id=vc["recipient_id"],
                task_id=task_id,
                contract_id=vc["contract_id"],
                event_type="VERIFIED_CONTRIBUTION",
                score_delta=DELTA_VERIFIED_SUCCESS,
                reason=f"Human approved task {task_id} (role={vc['role']})",
                evidence_ref=task_id,
            )

    elif action == TaskControlAction.REJECT:
        if current != TaskState.REVIEW_REQUIRED:
            raise EngineError(409, "INVALID_TRANSITION", f"Cannot reject task in state {current.value}.")
        conn.execute(
            """
            UPDATE tasks SET state = ?, human_decision = 'REJECTED', human_decision_reason = ?, updated_at = ?
            WHERE task_id = ? AND state = 'REVIEW_REQUIRED'
            """,
            (TaskState.REJECTED.value, reason, now, task_id),
        )

    elif action == TaskControlAction.STOP:
        if current not in (TaskState.CLAIMED, TaskState.IN_PROGRESS, TaskState.VERIFYING, TaskState.BLOCKED):
            raise EngineError(409, "INVALID_TRANSITION", f"Cannot stop task in state {current.value}.")
        conn.execute(
            """
            UPDATE tasks SET state = ?, human_decision = 'STOPPED', human_decision_reason = ?, updated_at = ?
            WHERE task_id = ?
            """,
            (TaskState.STOPPED.value, reason, now, task_id),
        )

    elif action == TaskControlAction.CANCEL:
        if current != TaskState.CREATED:
            raise EngineError(409, "INVALID_TRANSITION", f"Can only cancel CREATED tasks (got {current.value}).")
        conn.execute(
            """
            UPDATE tasks SET state = ?, human_decision = 'CANCELLED', human_decision_reason = ?, updated_at = ?
            WHERE task_id = ? AND state = 'CREATED'
            """,
            (TaskState.CANCELLED.value, reason, now, task_id),
        )

    write_audit_event(
        conn,
        actor_id=admin_id,
        event_type="TASK_CONTROL",
        outcome="SUCCESS",
        task_id=task_id,
        details={"action": action.value, "from": current.value, "reason": reason},
    )
    updated = conn.execute("SELECT * FROM tasks WHERE task_id = ?", (task_id,)).fetchone()
    return row_to_task(updated)
