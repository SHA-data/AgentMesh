"""FastAPI Hub application and Phase 1+ API routes for AgentMesh."""

from __future__ import annotations

import json
import os
import secrets
import sqlite3
import uuid
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, Header, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from agentmesh.db import consume_nonce, get_connection, init_db, transaction, write_audit_event
from agentmesh.engine import (
    EngineError,
    ack_message,
    claim_task,
    control_task,
    create_task,
    discover_candidates,
    poll_inbox,
    process_signed_message,
    query_open_tasks,
    query_task_artifacts,
    row_to_task,
)
from agentmesh.models import (
    AgentControlAction,
    AgentControlRequest,
    AgentProfile,
    AgentRegisterRequest,
    AgentStatus,
    AvailabilityStatus,
    ChallengeRequest,
    ChallengeResponse,
    ChallengeStatus,
    ContractRead,
    DiscoveryResponse,
    ErrorResponse,
    NetworkAction,
    NetworkControlRequest,
    NetworkState,
    NetworkStatusRead,
    Permission,
    SignedActionRequest,
    SignedEnvelope,
    TaskControlRequest,
    TaskCreateRequest,
    TaskRead,
    TrustEventRead,
    TrustPassport,
    TrustStatus,
)
from agentmesh.security import (
    assign_server_permissions,
    challenge_expiry_str,
    check_admin_token,
    derive_agent_id,
    format_utc,
    is_timestamp_fresh,
    parse_utc,
    public_key_fingerprint,
    utc_now,
    verify_bytes,
    verify_payload_dict,
)


class AppError(Exception):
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


def _row_to_agent_profile(row: sqlite3.Row) -> AgentProfile:
    return AgentProfile(
        agent_id=row["agent_id"],
        display_name=row["display_name"],
        public_key=row["public_key"],
        owner_label=row["owner_label"],
        capabilities=json.loads(row["capabilities_json"]),
        permissions=json.loads(row["permissions_json"]),
        status=AgentStatus(row["status"]),
        availability=AvailabilityStatus(row["availability"]),
        reputation_score=row["reputation_score"],
        trust_status=TrustStatus(row["trust_status"]),
        created_at=row["created_at"],
        last_seen_at=row["last_seen_at"],
    )


def _get_network_state(conn: sqlite3.Connection) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM network_state WHERE id = 1").fetchone()
    if row is None:
        raise AppError(500, "INTERNAL_ERROR", "Network state is not initialized.")
    return row


def _require_network_normal(conn: sqlite3.Connection) -> None:
    ns = _get_network_state(conn)
    state = NetworkState(ns["state"])
    if state == NetworkState.PAUSED:
        raise AppError(423, "NETWORK_PAUSED", "Network is paused; mutation is blocked.")
    if state == NetworkState.STOPPED:
        raise AppError(409, "NETWORK_STOPPED", "Network is stopped; mutation is blocked.")


def _authenticate_agent_request(
    conn: sqlite3.Connection,
    *,
    sender_id: str,
    nonce: str,
    timestamp: str,
    body_dict: dict[str, Any],
    required_permission: str | None = None,
) -> sqlite3.Row:
    """Authenticate signed agent request, verify active status, freshness, and nonce."""
    row = conn.execute("SELECT * FROM agents WHERE agent_id = ?", (sender_id,)).fetchone()
    if row is None:
        write_audit_event(
            conn,
            actor_id=sender_id,
            event_type="AUTH_FAILED",
            outcome="REJECTED",
            details={"reason": "UNKNOWN_AGENT"},
        )
        raise AppError(401, "INVALID_SIGNATURE", "Unknown agent identity.")

    if not verify_payload_dict(body_dict, row["public_key"]):
        write_audit_event(
            conn,
            actor_id=sender_id,
            event_type="AUTH_FAILED",
            outcome="REJECTED",
            details={"reason": "INVALID_SIGNATURE"},
        )
        raise AppError(401, "INVALID_SIGNATURE", "The request signature could not be verified.")

    if not is_timestamp_fresh(timestamp):
        write_audit_event(
            conn,
            actor_id=sender_id,
            event_type="AUTH_FAILED",
            outcome="REJECTED",
            details={"reason": "STALE_TIMESTAMP", "timestamp": timestamp},
        )
        raise AppError(401, "STALE_TIMESTAMP", "Request timestamp is outside the freshness window.")

    if row["status"] != AgentStatus.ACTIVE.value:
        write_audit_event(
            conn,
            actor_id=sender_id,
            event_type="AUTHZ_FAILED",
            outcome="REJECTED",
            details={"reason": "AGENT_NOT_ACTIVE", "status": row["status"]},
        )
        raise AppError(403, "AGENT_REVOKED", f"Agent status is {row['status']}.")

    if required_permission:
        perms = json.loads(row["permissions_json"])
        if required_permission not in perms:
            write_audit_event(
                conn,
                actor_id=sender_id,
                event_type="AUTHZ_FAILED",
                outcome="REJECTED",
                details={"reason": "INSUFFICIENT_PERMISSION", "required": required_permission},
            )
            raise AppError(
                403,
                "INSUFFICIENT_PERMISSION",
                f"Agent lacks required permission: {required_permission}.",
            )

    if not consume_nonce(conn, sender_id, nonce):
        write_audit_event(
            conn,
            actor_id=sender_id,
            event_type="REPLAY_BLOCKED",
            outcome="REJECTED",
            details={"reason": "DUPLICATE_NONCE", "nonce": nonce},
        )
        raise AppError(409, "DUPLICATE_NONCE", "Nonce has already been used.")

    conn.execute(
        "UPDATE agents SET last_seen_at = ? WHERE agent_id = ?",
        (format_utc(), sender_id),
    )
    return row


def create_app(
    db_path: str | Path | None = None,
    fixture_path: str | Path | None = None,
    enrollment_allowlist: dict[str, str] | None = None,
) -> FastAPI:
    resolved_db = Path(db_path or os.environ.get("AGENTMESH_DB_PATH", "data/agentmesh.db"))
    resolved_fixture = Path(
        fixture_path or os.environ.get("AGENTMESH_FIXTURE_PATH", "data/fixtures/nexora_evidence.json")
    )
    init_db(resolved_db)

    allowlist: dict[str, str] = dict(enrollment_allowlist or {})
    env_allowlist = os.environ.get("AGENTMESH_ENROLLMENT_JSON", "").strip()
    if env_allowlist and not enrollment_allowlist:
        allowlist = json.loads(env_allowlist)

    app = FastAPI(title="AgentMesh Hub", version="2.1.0")
    app.state.db_path = resolved_db
    app.state.fixture_path = resolved_fixture
    app.state.enrollment_allowlist = allowlist

    @app.exception_handler(AppError)
    async def app_error_handler(_request: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content=ErrorResponse(
                code=exc.code,
                message=exc.message,
                details=exc.details,
            ).model_dump(),
        )

    @app.exception_handler(EngineError)
    async def engine_error_handler(_request: Request, exc: EngineError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content=ErrorResponse(
                code=exc.code,
                message=exc.message,
                details=exc.details,
            ).model_dump(),
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(_request: Request, exc: RequestValidationError) -> JSONResponse:
        return JSONResponse(
            status_code=400,
            content=ErrorResponse(
                code="MALFORMED_REQUEST",
                message="Request validation failed.",
                details={"errors": exc.errors()},
            ).model_dump(),
        )

    @app.exception_handler(Exception)
    async def unhandled_error_handler(_request: Request, _exc: Exception) -> JSONResponse:
        return JSONResponse(
            status_code=500,
            content=ErrorResponse(
                code="INTERNAL_ERROR",
                message="An unexpected internal error occurred.",
                details={},
            ).model_dump(),
        )

    def require_admin(x_admin_token: str | None = Header(default=None, alias="X-Admin-Token")) -> str:
        ok, reason = check_admin_token(x_admin_token)
        if not ok:
            if reason == "ADMIN_NOT_CONFIGURED":
                raise AppError(503, "ADMIN_NOT_CONFIGURED", "Admin token is not configured.")
            raise AppError(401, "MISSING_AUTH", "Valid X-Admin-Token is required.")
        return "admin"

    # -----------------------------------------------------------------------
    # Phase 1 Routes: Auth, Registration, Directory, Trust Passport, Controls
    # -----------------------------------------------------------------------

    @app.post("/auth/challenge", response_model=ChallengeResponse)
    def issue_challenge(req: ChallengeRequest) -> ChallengeResponse:
        try:
            fp = public_key_fingerprint(req.public_key)
        except ValueError as exc:
            raise AppError(400, "MALFORMED_REQUEST", str(exc)) from exc

        challenge_id = f"chg_{uuid.uuid4().hex[:16]}"
        challenge_value = secrets.token_urlsafe(32)
        now = format_utc()
        expires_at = challenge_expiry_str()

        conn = get_connection(resolved_db)
        try:
            with transaction(conn):
                conn.execute(
                    """
                    INSERT INTO registration_challenges (
                        challenge_id, public_key_fingerprint, challenge_value,
                        created_at, expires_at, consumed_at, status
                    ) VALUES (?, ?, ?, ?, ?, NULL, ?)
                    """,
                    (
                        challenge_id,
                        fp,
                        challenge_value,
                        now,
                        expires_at,
                        ChallengeStatus.ISSUED.value,
                    ),
                )
                write_audit_event(
                    conn,
                    actor_id=fp[:24],
                    event_type="CHALLENGE_ISSUED",
                    outcome="SUCCESS",
                    details={"challenge_id": challenge_id, "attempt_id": req.attempt_id},
                )
        finally:
            conn.close()

        return ChallengeResponse(
            challenge_id=challenge_id,
            public_key_fingerprint=fp,
            challenge_value=challenge_value,
            expires_at=expires_at,
        )

    @app.post("/agents/register", response_model=AgentProfile, status_code=201)
    def register_agent(req: AgentRegisterRequest) -> AgentProfile:
        try:
            fp = public_key_fingerprint(req.public_key)
            agent_id = derive_agent_id(req.public_key)
        except ValueError as exc:
            raise AppError(400, "MALFORMED_REQUEST", str(exc)) from exc

        conn = get_connection(resolved_db)
        try:
            with transaction(conn):
                chg = conn.execute(
                    "SELECT * FROM registration_challenges WHERE challenge_id = ?",
                    (req.challenge_id,),
                ).fetchone()
                if chg is None:
                    write_audit_event(
                        conn,
                        actor_id=agent_id,
                        event_type="REGISTRATION_REJECTED",
                        outcome="REJECTED",
                        details={"reason": "CHALLENGE_NOT_FOUND"},
                    )
                    raise AppError(404, "NOT_FOUND", "Registration challenge not found.")

                if chg["public_key_fingerprint"] != fp:
                    write_audit_event(
                        conn,
                        actor_id=agent_id,
                        event_type="REGISTRATION_REJECTED",
                        outcome="REJECTED",
                        details={"reason": "CHALLENGE_KEY_MISMATCH"},
                    )
                    raise AppError(401, "INVALID_SIGNATURE", "Challenge is not bound to this public key.")

                if chg["status"] != ChallengeStatus.ISSUED.value:
                    write_audit_event(
                        conn,
                        actor_id=agent_id,
                        event_type="REGISTRATION_REJECTED",
                        outcome="REJECTED",
                        details={"reason": "CHALLENGE_ALREADY_USED", "status": chg["status"]},
                    )
                    raise AppError(409, "CHALLENGE_CONSUMED", "Challenge has already been used or expired.")

                if utc_now() > parse_utc(chg["expires_at"]):
                    conn.execute(
                        "UPDATE registration_challenges SET status = ? WHERE challenge_id = ?",
                        (ChallengeStatus.EXPIRED.value, req.challenge_id),
                    )
                    write_audit_event(
                        conn,
                        actor_id=agent_id,
                        event_type="REGISTRATION_REJECTED",
                        outcome="REJECTED",
                        details={"reason": "CHALLENGE_EXPIRED"},
                    )
                    raise AppError(401, "CHALLENGE_EXPIRED", "Registration challenge has expired.")

                if not verify_bytes(chg["challenge_value"].encode("utf-8"), req.challenge_signature, req.public_key):
                    write_audit_event(
                        conn,
                        actor_id=agent_id,
                        event_type="REGISTRATION_REJECTED",
                        outcome="REJECTED",
                        details={"reason": "INVALID_POP_SIGNATURE"},
                    )
                    raise AppError(401, "INVALID_SIGNATURE", "Proof-of-possession signature is invalid.")

                now = format_utc()
                cur = conn.execute(
                    """
                    UPDATE registration_challenges
                    SET status = ?, consumed_at = ?
                    WHERE challenge_id = ? AND status = ?
                    """,
                    (ChallengeStatus.CONSUMED.value, now, req.challenge_id, ChallengeStatus.ISSUED.value),
                )
                if cur.rowcount != 1:
                    raise AppError(409, "CHALLENGE_CONSUMED", "Challenge could not be consumed.")

                permissions = assign_server_permissions(fp, req.requested_role, app.state.enrollment_allowlist)

                try:
                    conn.execute(
                        """
                        INSERT INTO agents (
                            agent_id, display_name, public_key, owner_label,
                            capabilities_json, permissions_json, status, availability,
                            reputation_score, trust_status, created_at, last_seen_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            agent_id,
                            req.display_name,
                            req.public_key,
                            req.owner_label,
                            json.dumps(req.capabilities),
                            json.dumps(permissions),
                            AgentStatus.ACTIVE.value,
                            AvailabilityStatus.AVAILABLE.value,
                            20.0,
                            TrustStatus.PROVISIONAL.value,
                            now,
                            now,
                        ),
                    )
                except sqlite3.IntegrityError as exc:
                    raise AppError(409, "AGENT_ALREADY_REGISTERED", "Public key is already registered.") from exc

                write_audit_event(
                    conn,
                    actor_id=agent_id,
                    event_type="AGENT_REGISTERED",
                    outcome="SUCCESS",
                    details={"display_name": req.display_name, "permissions": permissions},
                )
                row = conn.execute("SELECT * FROM agents WHERE agent_id = ?", (agent_id,)).fetchone()
                return _row_to_agent_profile(row)
        finally:
            conn.close()

    @app.get("/network/status", response_model=NetworkStatusRead)
    def get_network_status() -> NetworkStatusRead:
        conn = get_connection(resolved_db)
        try:
            row = _get_network_state(conn)
            return NetworkStatusRead(
                state=NetworkState(row["state"]),
                reason=row["reason"],
                updated_by=row["updated_by"],
                updated_at=row["updated_at"],
            )
        finally:
            conn.close()

    @app.post("/network/control", response_model=NetworkStatusRead)
    def control_network(
        req: NetworkControlRequest,
        admin: str = Depends(require_admin),
    ) -> NetworkStatusRead:
        conn = get_connection(resolved_db)
        try:
            with transaction(conn):
                cur_row = _get_network_state(conn)
                current = NetworkState(cur_row["state"])

                if req.action == NetworkAction.PAUSE:
                    if current != NetworkState.NORMAL:
                        raise AppError(409, "INVALID_TRANSITION", f"Cannot pause from {current.value}.")
                    target = NetworkState.PAUSED
                elif req.action == NetworkAction.RESUME:
                    if current != NetworkState.PAUSED:
                        raise AppError(409, "INVALID_TRANSITION", f"Cannot resume from {current.value}.")
                    target = NetworkState.NORMAL
                elif req.action == NetworkAction.STOP:
                    if current == NetworkState.STOPPED:
                        raise AppError(409, "INVALID_TRANSITION", "Network is already stopped.")
                    target = NetworkState.STOPPED
                else:
                    raise AppError(400, "MALFORMED_REQUEST", "Unsupported network action.")

                now = format_utc()
                upd = conn.execute(
                    """
                    UPDATE network_state
                    SET state = ?, reason = ?, updated_by = ?, updated_at = ?
                    WHERE id = 1 AND state = ?
                    """,
                    (target.value, req.reason, admin, now, current.value),
                )
                if upd.rowcount != 1:
                    raise AppError(409, "INVALID_TRANSITION", "Concurrent network state change detected.")

                write_audit_event(
                    conn,
                    actor_id=admin,
                    event_type="NETWORK_CONTROL",
                    outcome="SUCCESS",
                    details={"from": current.value, "to": target.value, "reason": req.reason},
                )
                return NetworkStatusRead(
                    state=target,
                    reason=req.reason,
                    updated_by=admin,
                    updated_at=now,
                )
        finally:
            conn.close()

    @app.get("/agents", response_model=list[AgentProfile])
    def list_agents() -> list[AgentProfile]:
        conn = get_connection(resolved_db)
        try:
            rows = conn.execute("SELECT * FROM agents ORDER BY reputation_score DESC, created_at ASC").fetchall()
            return [_row_to_agent_profile(r) for r in rows]
        finally:
            conn.close()

    @app.get("/agents/{agent_id}", response_model=TrustPassport)
    def get_agent_passport(agent_id: str) -> TrustPassport:
        conn = get_connection(resolved_db)
        try:
            row = conn.execute("SELECT * FROM agents WHERE agent_id = ?", (agent_id,)).fetchone()
            if row is None:
                raise AppError(404, "NOT_FOUND", "Agent not found.")
            profile = _row_to_agent_profile(row)

            te_rows = conn.execute(
                "SELECT * FROM trust_events WHERE agent_id = ? ORDER BY created_at DESC LIMIT 25",
                (agent_id,),
            ).fetchall()
            trust_events = [
                TrustEventRead(
                    trust_event_id=r["trust_event_id"],
                    agent_id=r["agent_id"],
                    task_id=r["task_id"],
                    contract_id=r["contract_id"],
                    event_type=r["event_type"],
                    score_delta=r["score_delta"],
                    reason=r["reason"],
                    evidence_ref=r["evidence_ref"],
                    created_at=r["created_at"],
                )
                for r in te_rows
            ]

            c_rows = conn.execute(
                "SELECT contract_id, task_id, role, status, updated_at FROM contracts WHERE recipient_id = ? ORDER BY created_at DESC",
                (agent_id,),
            ).fetchall()
            completed = sum(1 for r in c_rows if r["status"] == "VERIFIED")
            failed = sum(1 for r in c_rows if r["status"] == "FAILED")
            rejected = sum(1 for r in c_rows if r["status"] == "REJECTED")

            rev_rows = conn.execute(
                """
                SELECT sender_id, contract_id, task_id, payload_json, created_at
                FROM messages
                WHERE message_type = 'PEER_REVIEW' AND review_target_id = ?
                ORDER BY created_at DESC
                """,
                (agent_id,),
            ).fetchall()
            reviews = [
                {
                    "reviewer_id": r["sender_id"],
                    "contract_id": r["contract_id"],
                    "task_id": r["task_id"],
                    "payload": json.loads(r["payload_json"]),
                    "created_at": r["created_at"],
                }
                for r in rev_rows
            ]

            return TrustPassport(
                profile=profile,
                score_is_provisional=(profile.trust_status == TrustStatus.PROVISIONAL),
                completed_tasks=completed,
                failed_tasks=failed,
                rejected_tasks=rejected,
                recent_trust_events=trust_events,
                contracts_summary=[dict(r) for r in c_rows],
                peer_reviews_received=reviews,
            )
        finally:
            conn.close()

    @app.post("/agents/{agent_id}/control", response_model=AgentProfile)
    def control_agent(
        agent_id: str,
        req: AgentControlRequest,
        admin: str = Depends(require_admin),
    ) -> AgentProfile:
        conn = get_connection(resolved_db)
        try:
            with transaction(conn):
                row = conn.execute("SELECT * FROM agents WHERE agent_id = ?", (agent_id,)).fetchone()
                if row is None:
                    raise AppError(404, "NOT_FOUND", "Agent not found.")
                current = AgentStatus(row["status"])
                if req.action == AgentControlAction.SUSPEND:
                    target = AgentStatus.SUSPENDED
                elif req.action == AgentControlAction.REVOKE:
                    target = AgentStatus.REVOKED
                elif req.action == AgentControlAction.REACTIVATE:
                    if current == AgentStatus.REVOKED:
                        raise AppError(409, "INVALID_TRANSITION", "Revoked agent cannot be reactivated.")
                    target = AgentStatus.ACTIVE
                else:
                    raise AppError(400, "MALFORMED_REQUEST", "Invalid agent control action.")

                conn.execute(
                    "UPDATE agents SET status = ? WHERE agent_id = ?",
                    (target.value, agent_id),
                )
                write_audit_event(
                    conn,
                    actor_id=admin,
                    event_type="AGENT_CONTROL",
                    outcome="SUCCESS",
                    details={"agent_id": agent_id, "from": current.value, "to": target.value, "reason": req.reason},
                )
                updated = conn.execute("SELECT * FROM agents WHERE agent_id = ?", (agent_id,)).fetchone()
                return _row_to_agent_profile(updated)
        finally:
            conn.close()

    @app.get("/audit")
    def get_audit(
        task_id: str | None = None,
        event_type: str | None = None,
        limit: int = 100,
        _admin: str = Depends(require_admin),
    ) -> list[dict[str, Any]]:
        conn = get_connection(resolved_db)
        try:
            clauses: list[str] = []
            params: list[Any] = []
            if task_id:
                clauses.append("task_id = ?")
                params.append(task_id)
            if event_type:
                clauses.append("event_type = ?")
                params.append(event_type)
            where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
            params.append(min(max(limit, 1), 500))
            rows = conn.execute(
                f"SELECT * FROM audit_events {where} ORDER BY created_at DESC LIMIT ?",
                params,
            ).fetchall()
            return [
                {
                    "audit_event_id": r["audit_event_id"],
                    "actor_id": r["actor_id"],
                    "event_type": r["event_type"],
                    "task_id": r["task_id"],
                    "contract_id": r["contract_id"],
                    "message_id": r["message_id"],
                    "outcome": r["outcome"],
                    "details": json.loads(r["details_json"]),
                    "created_at": r["created_at"],
                }
                for r in rows
            ]
        finally:
            conn.close()

    # -----------------------------------------------------------------------
    # Helper for signed non-message POSTs
    # -----------------------------------------------------------------------

    def _verify_action_request(
        conn: sqlite3.Connection,
        request: Request,
        req: SignedActionRequest,
        *,
        required_permission: str | None = None,
        require_normal_network: bool = False,
        block_if_stopped: bool = True,
    ) -> sqlite3.Row:
        if req.method != request.method or req.path != request.url.path or req.query != request.url.query:
            raise AppError(
                401,
                "INVALID_SIGNATURE",
                "Signed request method/path/query does not match HTTP request.",
            )
        if require_normal_network:
            _require_network_normal(conn)
        elif block_if_stopped:
            ns = NetworkState(_get_network_state(conn)["state"])
            if ns == NetworkState.STOPPED:
                raise AppError(409, "NETWORK_STOPPED", "Network is stopped; operation is blocked.")

        return _authenticate_agent_request(
            conn,
            sender_id=req.sender_id,
            nonce=req.nonce,
            timestamp=req.timestamp,
            body_dict=req.model_dump(),
            required_permission=required_permission,
        )

    # -----------------------------------------------------------------------
    # Phase 2–5 Routes: Tasks, Discovery, Inbox, Messages, Artifacts, Control
    # -----------------------------------------------------------------------

    @app.post("/tasks", response_model=TaskRead, status_code=201)
    def api_create_task(req: TaskCreateRequest, _admin: str = Depends(require_admin)) -> TaskRead:
        conn = get_connection(resolved_db)
        try:
            with transaction(conn):
                return create_task(
                    conn,
                    title=req.title,
                    description=req.description,
                    dataset_ref=req.dataset_ref,
                    created_by=req.created_by,
                )
        finally:
            conn.close()

    @app.get("/tasks", response_model=list[TaskRead])
    def api_list_tasks() -> list[TaskRead]:
        conn = get_connection(resolved_db)
        try:
            rows = conn.execute("SELECT * FROM tasks ORDER BY created_at DESC").fetchall()
            return [row_to_task(r) for r in rows]
        finally:
            conn.close()

    @app.get("/tasks/{task_id}")
    def api_get_task(task_id: str) -> dict[str, Any]:
        conn = get_connection(resolved_db)
        try:
            row = conn.execute("SELECT * FROM tasks WHERE task_id = ?", (task_id,)).fetchone()
            if row is None:
                raise AppError(404, "NOT_FOUND", "Task not found.")
            ctrs = conn.execute(
                "SELECT * FROM contracts WHERE task_id = ? ORDER BY created_at ASC",
                (task_id,),
            ).fetchall()
            contracts = [
                ContractRead(
                    contract_id=c["contract_id"],
                    task_id=c["task_id"],
                    requester_id=c["requester_id"],
                    recipient_id=c["recipient_id"],
                    role=c["role"],
                    required_capability=c["required_capability"],
                    artifact_type=c["artifact_type"],
                    scope=json.loads(c["scope_json"]),
                    status=c["status"],
                    expires_at=c["expires_at"],
                    created_at=c["created_at"],
                    updated_at=c["updated_at"],
                ).model_dump()
                for c in ctrs
            ]
            eval_row = conn.execute(
                """
                SELECT details_json, outcome, created_at FROM audit_events
                WHERE task_id = ? AND event_type = 'DETERMINISTIC_EVALUATION'
                ORDER BY created_at DESC LIMIT 1
                """,
                (task_id,),
            ).fetchone()
            evaluation = json.loads(eval_row["details_json"]) if eval_row else None
            return {
                "task": row_to_task(row).model_dump(),
                "contracts": contracts,
                "evaluation": evaluation,
            }
        finally:
            conn.close()

    @app.post("/tasks/open/query", response_model=list[TaskRead])
    def api_query_open_tasks(request: Request, req: SignedActionRequest) -> list[TaskRead]:
        conn = get_connection(resolved_db)
        try:
            with transaction(conn):
                agent_row = _verify_action_request(
                    conn,
                    request,
                    req,
                    required_permission=Permission.TASK_QUERY.value,
                    require_normal_network=False,
                    block_if_stopped=True,
                )
                return query_open_tasks(conn, agent_row["agent_id"])
        finally:
            conn.close()

    @app.post("/tasks/{task_id}/claim", response_model=TaskRead)
    def api_claim_task(task_id: str, request: Request, req: SignedActionRequest) -> TaskRead:
        conn = get_connection(resolved_db)
        try:
            with transaction(conn):
                agent_row = _verify_action_request(
                    conn,
                    request,
                    req,
                    required_permission=Permission.TASK_CLAIM.value,
                    require_normal_network=True,
                )
                return claim_task(conn, task_id, agent_row)
        finally:
            conn.close()

    @app.post("/discovery/query", response_model=DiscoveryResponse)
    def api_discovery_query(request: Request, req: SignedActionRequest) -> DiscoveryResponse:
        conn = get_connection(resolved_db)
        try:
            with transaction(conn):
                agent_row = _verify_action_request(
                    conn,
                    request,
                    req,
                    required_permission=Permission.DISCOVERY_QUERY.value,
                    require_normal_network=False,
                    block_if_stopped=True,
                )
                task_id = str(req.payload.get("task_id", ""))
                req_cap = str(req.payload.get("required_capability", ""))
                if not task_id or not req_cap:
                    raise AppError(422, "SCHEMA_VALIDATION_FAILED", "Discovery requires task_id and required_capability.")
                candidates = discover_candidates(
                    conn,
                    requester_id=agent_row["agent_id"],
                    task_id=task_id,
                    required_capability=req_cap,
                    excluded_agent_ids=req.payload.get("excluded_agent_ids"),
                    min_reputation=req.payload.get("min_reputation"),
                )
                return DiscoveryResponse(
                    task_id=task_id,
                    required_capability=req_cap,
                    candidates=candidates,
                )
        finally:
            conn.close()

    @app.post("/agents/me/inbox/poll")
    def api_poll_inbox(request: Request, req: SignedActionRequest) -> dict[str, Any]:
        conn = get_connection(resolved_db)
        try:
            with transaction(conn):
                agent_row = _verify_action_request(
                    conn,
                    request,
                    req,
                    required_permission=Permission.INBOX_POLL.value,
                    require_normal_network=False,
                    block_if_stopped=False,
                )
                msgs = poll_inbox(conn, agent_row["agent_id"])
                return {"agent_id": agent_row["agent_id"], "messages": msgs}
        finally:
            conn.close()

    @app.post("/messages")
    def api_post_message(envelope: SignedEnvelope) -> dict[str, Any]:
        conn = get_connection(resolved_db)
        try:
            with transaction(conn):
                _require_network_normal(conn)
                _authenticate_agent_request(
                    conn,
                    sender_id=envelope.sender_id,
                    nonce=envelope.nonce,
                    timestamp=envelope.timestamp,
                    body_dict=envelope.model_dump(),
                    required_permission=Permission.MESSAGE_SEND.value,
                )
                return process_signed_message(
                    conn,
                    envelope,
                    fixture_path=resolved_fixture,
                )
        finally:
            conn.close()

    @app.post("/messages/{message_id}/ack")
    def api_ack_message(message_id: str, request: Request, req: SignedActionRequest) -> dict[str, Any]:
        conn = get_connection(resolved_db)
        try:
            with transaction(conn):
                agent_row = _verify_action_request(
                    conn,
                    request,
                    req,
                    required_permission=Permission.INBOX_POLL.value,
                    require_normal_network=False,
                    block_if_stopped=True,
                )
                return ack_message(conn, message_id, agent_row["agent_id"])
        finally:
            conn.close()

    @app.post("/tasks/{task_id}/artifacts/query")
    def api_query_artifacts(
        task_id: str,
        request: Request,
        req: SignedActionRequest | None = None,
        x_admin_token: str | None = Header(default=None, alias="X-Admin-Token"),
    ) -> dict[str, Any]:
        conn = get_connection(resolved_db)
        try:
            if x_admin_token is not None:
                ok, _ = check_admin_token(x_admin_token)
                if not ok:
                    raise AppError(401, "MISSING_AUTH", "Invalid X-Admin-Token.")
                artifacts = query_task_artifacts(conn, task_id, "admin", is_admin=True)
                return {"task_id": task_id, "artifacts": artifacts}

            if req is None:
                raise AppError(401, "MISSING_AUTH", "Signed agent request or X-Admin-Token is required.")
            with transaction(conn):
                agent_row = _verify_action_request(
                    conn,
                    request,
                    req,
                    required_permission=None,
                    require_normal_network=False,
                    block_if_stopped=False,
                )
                artifacts = query_task_artifacts(conn, task_id, agent_row["agent_id"], is_admin=False)
                return {"task_id": task_id, "artifacts": artifacts}
        finally:
            conn.close()

    @app.post("/tasks/{task_id}/control", response_model=TaskRead)
    def api_control_task(
        task_id: str,
        req: TaskControlRequest,
        admin: str = Depends(require_admin),
    ) -> TaskRead:
        conn = get_connection(resolved_db)
        try:
            with transaction(conn):
                return control_task(
                    conn,
                    task_id=task_id,
                    action=req.action,
                    reason=req.reason,
                    admin_id=admin,
                )
        finally:
            conn.close()

    return app
