"""Comprehensive Phase 2-5 tests: claims, discovery, contracts, inbox, evaluation, trust, controls, attacks."""

from __future__ import annotations

import json
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from agentmesh.api import create_app
from agentmesh.db import get_connection, transaction
from agentmesh.security import (
    derive_agent_id,
    format_utc,
    generate_keypair,
    generate_nonce,
    public_key_fingerprint,
    sign_bytes,
    sign_payload_dict,
    utc_now,
)

ADMIN_HEADERS = {"X-Admin-Token": "test-admin-secret"}


def _register(client: TestClient, display_name: str, capabilities: list[str], role: str) -> dict:
    priv, pub = generate_keypair()
    agent_id = derive_agent_id(pub)
    chg = client.post("/auth/challenge", json={"public_key": pub, "attempt_id": f"att_{display_name}"}).json()
    sig = sign_bytes(chg["challenge_value"].encode("utf-8"), priv)
    res = client.post(
        "/agents/register",
        json={
            "public_key": pub,
            "display_name": display_name,
            "capabilities": capabilities,
            "requested_role": role,
            "challenge_id": chg["challenge_id"],
            "challenge_signature": sig,
        },
    )
    assert res.status_code == 201, res.text
    return {"agent_id": agent_id, "priv": priv, "pub": pub, "profile": res.json()}


def _signed_action(client: TestClient, agent: dict, path: str, payload: dict | None = None):
    body = {
        "sender_id": agent["agent_id"],
        "method": "POST",
        "path": path,
        "query": "",
        "timestamp": format_utc(),
        "nonce": generate_nonce(),
        "payload": payload or {},
    }
    body["signature"] = sign_payload_dict(body, agent["priv"])
    return client.post(path, json=body)


def _signed_message(
    client: TestClient,
    sender: dict,
    *,
    recipient_id: str,
    message_type: str,
    task_id: str | None = None,
    contract_id: str | None = None,
    review_target_id: str | None = None,
    payload: dict | None = None,
    message_id: str | None = None,
):
    env = {
        "protocol_version": "1.0",
        "message_id": message_id or f"msg_{uuid.uuid4().hex[:12]}",
        "sender_id": sender["agent_id"],
        "recipient_id": recipient_id,
        "message_type": message_type,
        "task_id": task_id,
        "contract_id": contract_id,
        "review_target_id": review_target_id,
        "timestamp": format_utc(),
        "nonce": generate_nonce(),
        "payload": payload or {},
    }
    env["signature"] = sign_payload_dict(env, sender["priv"])
    return client.post("/messages", json=env)


@pytest.fixture()
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("AGENTMESH_ADMIN_TOKEN", "test-admin-secret")
    db_path = tmp_path / "agentmesh_test.db"

    # Pre-generate keys so allowlist maps roles cleanly
    keys = {name: generate_keypair() for name in ("lead1", "lead2", "analyst_a", "analyst_b", "verifier")}
    allowlist = {
        public_key_fingerprint(keys["lead1"][1]): "lead",
        public_key_fingerprint(keys["lead2"][1]): "lead",
        public_key_fingerprint(keys["analyst_a"][1]): "analyst",
        public_key_fingerprint(keys["analyst_b"][1]): "analyst",
        public_key_fingerprint(keys["verifier"][1]): "verifier",
    }

    app = create_app(
        db_path=db_path,
        fixture_path=Path("data/fixtures/nexora_evidence.json"),
        enrollment_allowlist=allowlist,
    )
    client = TestClient(app)

    def reg_with_key(key_name: str, display_name: str, caps: list[str], role: str) -> dict:
        priv, pub = keys[key_name]
        agent_id = derive_agent_id(pub)
        chg = client.post("/auth/challenge", json={"public_key": pub, "attempt_id": f"att_{key_name}"}).json()
        sig = sign_bytes(chg["challenge_value"].encode("utf-8"), priv)
        res = client.post(
            "/agents/register",
            json={
                "public_key": pub,
                "display_name": display_name,
                "capabilities": caps,
                "requested_role": role,
                "challenge_id": chg["challenge_id"],
                "challenge_signature": sig,
            },
        )
        assert res.status_code == 201, res.text
        return {"agent_id": agent_id, "priv": priv, "pub": pub}

    agents = {
        "lead1": reg_with_key("lead1", "Researcher Lead", ["financial_research", "evidence_extraction", "task_coordination"], "lead"),
        "lead2": reg_with_key("lead2", "Competing Lead", ["financial_research", "task_coordination"], "lead"),
        "analyst_a": reg_with_key("analyst_a", "Analyst A", ["financial_analysis"], "analyst"),
        "analyst_b": reg_with_key("analyst_b", "Analyst B", ["financial_analysis"], "analyst"),
        "verifier": reg_with_key("verifier", "Verifier", ["independent_verification"], "verifier"),
    }
    return client, db_path, agents


def test_concurrent_task_claim_and_non_lead_offer_blocked(env):
    client, _, agents = env
    task = client.post(
        "/tasks",
        json={"title": "Nexora Audit", "description": "Investigate Nexora FY25"},
        headers=ADMIN_HEADERS,
    ).json()
    task_id = task["task_id"]

    # Open tasks query returns it
    open_tasks = _signed_action(client, agents["lead1"], "/tasks/open/query").json()
    assert any(t["task_id"] == task_id for t in open_tasks)

    # Concurrent claim race: exactly one wins
    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(_signed_action, client, agents["lead1"], f"/tasks/{task_id}/claim")
        f2 = pool.submit(_signed_action, client, agents["lead2"], f"/tasks/{task_id}/claim")
        statuses = sorted([f1.result().status_code, f2.result().status_code])
    assert statuses == [200, 409]

    # Non-lead (analyst_a) cannot send TASK_OFFER
    non_lead_offer = _signed_message(
        client,
        agents["analyst_a"],
        recipient_id=agents["analyst_b"]["agent_id"],
        message_type="TASK_OFFER",
        task_id=task_id,
        payload={
            "role": "analyst",
            "required_capability": "financial_analysis",
            "artifact_type": "financial_analysis",
            "scope": {"dataset_ref": "nexora_2025_v1"},
        },
    )
    assert non_lead_offer.status_code == 403


def test_inbox_poll_ack_idempotency_and_offer_expiry(env):
    client, db_path, agents = env
    task_id = client.post(
        "/tasks",
        json={"title": "Expiry Test", "description": "Test inbox and expiry"},
        headers=ADMIN_HEADERS,
    ).json()["task_id"]
    _signed_action(client, agents["lead1"], f"/tasks/{task_id}/claim")

    offer_resp = _signed_message(
        client,
        agents["lead1"],
        recipient_id=agents["analyst_a"]["agent_id"],
        message_type="TASK_OFFER",
        task_id=task_id,
        payload={
            "role": "analyst",
            "required_capability": "financial_analysis",
            "artifact_type": "financial_analysis",
            "scope": {"dataset_ref": "nexora_2025_v1"},
            "ttl_seconds": 60,
        },
    )
    assert offer_resp.status_code == 200
    contract_id = offer_resp.json()["contract_id"]
    msg_id = offer_resp.json()["message_id"]

    # Poll twice without ACK -> message is redelivered
    p1 = _signed_action(client, agents["analyst_a"], "/agents/me/inbox/poll").json()["messages"]
    p2 = _signed_action(client, agents["analyst_a"], "/agents/me/inbox/poll").json()["messages"]
    assert len(p1) == 1 and len(p2) == 1

    # Another agent cannot ACK analyst_a's message
    bad_ack = _signed_action(client, agents["analyst_b"], f"/messages/{msg_id}/ack")
    assert bad_ack.status_code == 403

    # Idempotent ACK by analyst_a
    assert _signed_action(client, agents["analyst_a"], f"/messages/{msg_id}/ack").status_code == 200
    assert _signed_action(client, agents["analyst_a"], f"/messages/{msg_id}/ack").status_code == 200
    p3 = _signed_action(client, agents["analyst_a"], "/agents/me/inbox/poll").json()["messages"]
    assert len(p3) == 0

    # Force contract expiry in DB and verify lazy expiry blocks acceptance
    conn = get_connection(db_path)
    with transaction(conn):
        past = format_utc(utc_now() - timedelta(seconds=10))
        conn.execute("UPDATE contracts SET expires_at = ? WHERE contract_id = ?", (past, contract_id))
    conn.close()

    late_accept = _signed_message(
        client,
        agents["analyst_a"],
        recipient_id=agents["lead1"]["agent_id"],
        message_type="TASK_ACCEPT",
        task_id=task_id,
        contract_id=contract_id,
    )
    assert late_accept.status_code == 409


def test_end_to_end_good_work_bad_work_and_attacks(env):
    client, _, agents = env
    lead = agents["lead1"]
    analyst_a = agents["analyst_a"]
    analyst_b = agents["analyst_b"]
    verifier = agents["verifier"]

    # 1. Create & claim Task 1 (Happy path with Analyst A)
    t1 = client.post(
        "/tasks",
        json={"title": "Nexora Investigation 1", "description": "Verify FY25 financials"},
        headers=ADMIN_HEADERS,
    ).json()["task_id"]
    assert _signed_action(client, lead, f"/tasks/{t1}/claim").status_code == 200

    # Lead discovers analysts
    disc = _signed_action(
        client, lead, "/discovery/query", {"task_id": t1, "required_capability": "financial_analysis"}
    )
    assert disc.status_code == 200
    cands = disc.json()["candidates"]
    assert len(cands) == 2

    # Lead offers Analyst A
    off_a = _signed_message(
        client,
        lead,
        recipient_id=analyst_a["agent_id"],
        message_type="TASK_OFFER",
        task_id=t1,
        payload={
            "role": "analyst",
            "required_capability": "financial_analysis",
            "artifact_type": "financial_analysis",
            "scope": {"dataset_ref": "nexora_2025_v1"},
        },
    ).json()
    ctr_a = off_a["contract_id"]
    assert _signed_message(
        client, analyst_a, recipient_id=lead["agent_id"], message_type="TASK_ACCEPT", task_id=t1, contract_id=ctr_a
    ).status_code == 200

    # Lead offers Verifier
    off_v = _signed_message(
        client,
        lead,
        recipient_id=verifier["agent_id"],
        message_type="TASK_OFFER",
        task_id=t1,
        payload={
            "role": "verifier",
            "required_capability": "independent_verification",
            "artifact_type": "verification_report",
            "scope": {"dataset_ref": "nexora_2025_v1"},
        },
    ).json()
    ctr_v = off_v["contract_id"]
    assert _signed_message(
        client, verifier, recipient_id=lead["agent_id"], message_type="TASK_ACCEPT", task_id=t1, contract_id=ctr_v
    ).status_code == 200

    # Get Lead contract_id from task detail
    t1_detail = client.get(f"/tasks/{t1}").json()
    ctr_lead = next(c["contract_id"] for c in t1_detail["contracts"] if c["role"] == "lead")

    # Lead submits evidence_pack
    assert _signed_message(
        client,
        lead,
        recipient_id="hub",
        message_type="ARTIFACT_SUBMISSION",
        task_id=t1,
        contract_id=ctr_lead,
        payload={
            "artifact_type": "evidence_pack",
            "evidence_refs": ["ev_001", "ev_002", "ev_003", "ev_004", "ev_005"],
            "contradictions_flagged": ["ev_005"],
        },
    ).status_code == 200

    # Analyst A submits accurate financial_analysis
    assert _signed_message(
        client,
        analyst_a,
        recipient_id="hub",
        message_type="ARTIFACT_SUBMISSION",
        task_id=t1,
        contract_id=ctr_a,
        payload={
            "artifact_type": "financial_analysis",
            "evidence_refs": ["ev_001", "ev_002", "ev_005"],
            "contradictions_flagged": ["ev_005"],
            "calculations": {
                "total_revenue": {"result": "4800000.00", "units": "USD"},
                "total_expenses": {"result": "3150000.00", "units": "USD"},
                "net_profit": {"result": "1650000.00", "units": "USD"},
                "q1_to_q4_revenue_growth_pct": {"result": "50.00", "units": "percent"},
                "net_profit_margin_pct": {"result": "34.38", "units": "percent"},
                "net_customer_growth": {"result": "300", "units": "customers"},
                "churn_rate_pct": {"result": "12.50", "units": "percent"},
            },
        },
    ).status_code == 200

    # Unrelated agent (analyst_b) cannot read task 1 artifacts
    assert _signed_action(client, analyst_b, f"/tasks/{t1}/artifacts/query").status_code == 403

    # Verifier retrieves artifacts and submits PASS report
    arts = _signed_action(client, verifier, f"/tasks/{t1}/artifacts/query").json()["artifacts"]
    assert len(arts) == 2

    ver_sub = _signed_message(
        client,
        verifier,
        recipient_id="hub",
        message_type="ARTIFACT_SUBMISSION",
        task_id=t1,
        contract_id=ctr_v,
        payload={
            "artifact_type": "verification_report",
            "verdict": "PASS",
            "blocking_issues": [],
            "notes": "All calculations match ev_001/ev_002 and ev_005 contradiction is noted.",
        },
    )
    assert ver_sub.status_code == 200
    assert ver_sub.json()["evaluation"]["overall_passed"] is True
    assert client.get(f"/tasks/{t1}").json()["task"]["state"] == "REVIEW_REQUIRED"

    # Human approves -> COMPLETED and +5 Trust Events
    app_resp = client.post(
        f"/tasks/{t1}/control",
        json={"action": "APPROVE", "reason": "Verified clean."},
        headers=ADMIN_HEADERS,
    )
    assert app_resp.status_code == 200
    assert app_resp.json()["state"] == "COMPLETED"
    assert client.get(f"/agents/{analyst_a['agent_id']}").json()["profile"]["reputation_score"] == 25.0

    # --- Attack 1: Impersonation ---
    forged = {
        "protocol_version": "1.0",
        "message_id": f"msg_{uuid.uuid4().hex[:12]}",
        "sender_id": analyst_a["agent_id"],  # claims to be Analyst A
        "recipient_id": "hub",
        "message_type": "PEER_REVIEW",
        "task_id": t1,
        "contract_id": ctr_v,
        "review_target_id": verifier["agent_id"],
        "timestamp": format_utc(),
        "nonce": generate_nonce(),
        "payload": {"rating": "good"},
    }
    forged["signature"] = sign_payload_dict(forged, analyst_b["priv"])  # signed by B!
    assert client.post("/messages", json=forged).status_code == 401

    # --- Attack 2: Fake Reviews ---
    # Self-review blocked
    assert _signed_message(
        client,
        analyst_a,
        recipient_id="hub",
        message_type="PEER_REVIEW",
        task_id=t1,
        contract_id=ctr_a,
        review_target_id=analyst_a["agent_id"],
        payload={"comment": "I am great"},
    ).status_code == 422

    # Non-participant review blocked
    assert _signed_message(
        client,
        analyst_b,
        recipient_id="hub",
        message_type="PEER_REVIEW",
        task_id=t1,
        contract_id=ctr_a,
        review_target_id=analyst_a["agent_id"],
        payload={"comment": "Fake review"},
    ).status_code == 403

    # Valid review succeeds once, duplicate blocked with 409
    assert _signed_message(
        client,
        lead,
        recipient_id="hub",
        message_type="PEER_REVIEW",
        task_id=t1,
        contract_id=ctr_a,
        review_target_id=analyst_a["agent_id"],
        payload={"comment": "Accurate work"},
    ).status_code == 200
    assert _signed_message(
        client,
        lead,
        recipient_id="hub",
        message_type="PEER_REVIEW",
        task_id=t1,
        contract_id=ctr_a,
        review_target_id=analyst_a["agent_id"],
        payload={"comment": "Duplicate"},
    ).status_code == 409

    # --- Attack 3: Bad Work by Analyst B ---
    t2 = client.post(
        "/tasks",
        json={"title": "Nexora Investigation 2", "description": "Bad work test"},
        headers=ADMIN_HEADERS,
    ).json()["task_id"]
    _signed_action(client, lead, f"/tasks/{t2}/claim")
    ctr_b = _signed_message(
        client,
        lead,
        recipient_id=analyst_b["agent_id"],
        message_type="TASK_OFFER",
        task_id=t2,
        payload={
            "role": "analyst",
            "required_capability": "financial_analysis",
            "artifact_type": "financial_analysis",
            "scope": {"dataset_ref": "nexora_2025_v1"},
        },
    ).json()["contract_id"]
    _signed_message(client, analyst_b, recipient_id=lead["agent_id"], message_type="TASK_ACCEPT", task_id=t2, contract_id=ctr_b)

    ctr_v2 = _signed_message(
        client,
        lead,
        recipient_id=verifier["agent_id"],
        message_type="TASK_OFFER",
        task_id=t2,
        payload={
            "role": "verifier",
            "required_capability": "independent_verification",
            "artifact_type": "verification_report",
            "scope": {"dataset_ref": "nexora_2025_v1"},
        },
    ).json()["contract_id"]
    _signed_message(client, verifier, recipient_id=lead["agent_id"], message_type="TASK_ACCEPT", task_id=t2, contract_id=ctr_v2)

    ctr_lead2 = next(c["contract_id"] for c in client.get(f"/tasks/{t2}").json()["contracts"] if c["role"] == "lead")
    _signed_message(
        client,
        lead,
        recipient_id="hub",
        message_type="ARTIFACT_SUBMISSION",
        task_id=t2,
        contract_id=ctr_lead2,
        payload={"artifact_type": "evidence_pack", "evidence_refs": ["ev_001", "ev_002"]},
    )
    # Analyst B submits planted wrong growth (100% from misleading memo) and unknown evidence ID
    _signed_message(
        client,
        analyst_b,
        recipient_id="hub",
        message_type="ARTIFACT_SUBMISSION",
        task_id=t2,
        contract_id=ctr_b,
        payload={
            "artifact_type": "financial_analysis",
            "evidence_refs": ["ev_001", "ev_999"],
            "contradictions_flagged": [],
            "calculations": {"q1_to_q4_revenue_growth_pct": {"result": "100.00", "units": "percent"}},
        },
    )
    # Even if Verifier mistakenly says PASS, deterministic evaluator rejects!
    bad_eval = _signed_message(
        client,
        verifier,
        recipient_id="hub",
        message_type="ARTIFACT_SUBMISSION",
        task_id=t2,
        contract_id=ctr_v2,
        payload={"artifact_type": "verification_report", "verdict": "PASS", "blocking_issues": []},
    ).json()
    assert bad_eval["evaluation"]["overall_passed"] is False
    assert client.get(f"/tasks/{t2}").json()["task"]["state"] == "FAILED"

    # Human cannot approve a FAILED task
    assert client.post(
        f"/tasks/{t2}/control",
        json={"action": "APPROVE", "reason": "Try override"},
        headers=ADMIN_HEADERS,
    ).status_code == 409

    # Analyst B dropped to 10.0 RESTRICTED, yet remains visible in discovery with RESTRICTED warning
    b_passport = client.get(f"/agents/{analyst_b['agent_id']}").json()["profile"]
    assert b_passport["reputation_score"] == 10.0
    assert b_passport["trust_status"] == "RESTRICTED"

    disc2 = _signed_action(
        client, lead, "/discovery/query", {"task_id": t2, "required_capability": "financial_analysis"}
    ).json()["candidates"]
    assert disc2[0]["agent_id"] == analyst_a["agent_id"]
    b_cand = next(c for c in disc2 if c["agent_id"] == analyst_b["agent_id"])
    assert "RESTRICTED" in b_cand["warnings"]

    # --- Network Pause Enforcement ---
    assert client.post(
        "/network/control", json={"action": "PAUSE", "reason": "Freeze"}, headers=ADMIN_HEADERS
    ).status_code == 200
    t3 = client.post("/tasks", json={"title": "Paused Test", "description": "Paused"}, headers=ADMIN_HEADERS).json()["task_id"]
    assert _signed_action(client, lead, f"/tasks/{t3}/claim").status_code == 423
    assert client.post("/network/control", json={"action": "RESUME", "reason": "Go"}, headers=ADMIN_HEADERS).status_code == 200
