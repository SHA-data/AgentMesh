"""Phase 1 tests: canonical JSON, Ed25519 identity, PoP registration, permissions, admin & network state."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from agentmesh.api import create_app
from agentmesh.models import Permission
from agentmesh.security import (
    canonical_json_bytes,
    derive_agent_id,
    generate_keypair,
    public_key_fingerprint,
    sign_bytes,
    sign_payload_dict,
    verify_payload_dict,
)


@pytest.fixture()
def client_and_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("AGENTMESH_ADMIN_TOKEN", "test-admin-secret")
    db_path = tmp_path / "test_phase1.db"
    priv_lead, pub_lead = generate_keypair()
    fp_lead = public_key_fingerprint(pub_lead)
    app = create_app(
        db_path=db_path,
        enrollment_allowlist={fp_lead: "lead"},
    )
    return TestClient(app), db_path, (priv_lead, pub_lead)


def test_canonical_json_key_order_unicode_and_nan():
    a = {"b": 1, "a": "café"}
    b = {"a": "café", "b": 1}
    assert canonical_json_bytes(a) == canonical_json_bytes(b)

    with pytest.raises(ValueError):
        canonical_json_bytes({"x": float("nan")})
    with pytest.raises(ValueError):
        canonical_json_bytes({"x": float("inf")})


def test_ed25519_sign_and_tamper_detection():
    priv, pub = generate_keypair()
    obj = {"sender_id": derive_agent_id(pub), "payload": {"amount": "100.00"}}
    sig = sign_payload_dict(obj, priv)
    signed = {**obj, "signature": sig}
    assert verify_payload_dict(signed, pub) is True

    tampered = {**signed, "payload": {"amount": "999.00"}}
    assert verify_payload_dict(tampered, pub) is False


def test_pop_registration_and_single_use_across_restart(client_and_db, monkeypatch: pytest.MonkeyPatch):
    client, db_path, (priv_lead, pub_lead) = client_and_db

    chg_resp = client.post("/auth/challenge", json={"public_key": pub_lead, "attempt_id": "att_1"})
    assert chg_resp.status_code == 200
    chg = chg_resp.json()

    # Wrong key fails PoP
    wrong_priv, _ = generate_keypair()
    bad_sig = sign_bytes(chg["challenge_value"].encode("utf-8"), wrong_priv)
    bad_reg = client.post(
        "/agents/register",
        json={
            "public_key": pub_lead,
            "display_name": "Researcher",
            "capabilities": ["financial_research"],
            "challenge_id": chg["challenge_id"],
            "challenge_signature": bad_sig,
        },
    )
    assert bad_reg.status_code == 401
    assert bad_reg.json()["code"] == "INVALID_SIGNATURE"

    # Valid PoP succeeds and gets server-assigned lead permissions
    good_sig = sign_bytes(chg["challenge_value"].encode("utf-8"), priv_lead)
    ok_reg = client.post(
        "/agents/register",
        json={
            "public_key": pub_lead,
            "display_name": "Researcher",
            "capabilities": ["financial_research"],
            "requested_role": "admin",  # should not grant admin
            "challenge_id": chg["challenge_id"],
            "challenge_signature": good_sig,
        },
    )
    assert ok_reg.status_code == 201
    profile = ok_reg.json()
    assert profile["reputation_score"] == 20.0
    assert profile["trust_status"] == "PROVISIONAL"
    assert Permission.TASK_CLAIM.value in profile["permissions"]

    # Challenge remains consumed across app restart
    app2 = create_app(db_path=db_path)
    client2 = TestClient(app2)
    reuse = client2.post(
        "/agents/register",
        json={
            "public_key": pub_lead,
            "display_name": "Researcher2",
            "capabilities": [],
            "challenge_id": chg["challenge_id"],
            "challenge_signature": good_sig,
        },
    )
    assert reuse.status_code == 409
    assert reuse.json()["code"] == "CHALLENGE_CONSUMED"


def test_open_registration_gets_least_privilege(client_and_db):
    client, _, _ = client_and_db
    priv, pub = generate_keypair()
    chg = client.post("/auth/challenge", json={"public_key": pub, "attempt_id": "att_open"}).json()
    sig = sign_bytes(chg["challenge_value"].encode("utf-8"), priv)
    reg = client.post(
        "/agents/register",
        json={
            "public_key": pub,
            "display_name": "Rogue",
            "capabilities": ["financial_research"],
            "requested_role": "lead",
            "challenge_id": chg["challenge_id"],
            "challenge_signature": sig,
        },
    )
    assert reg.status_code == 201
    perms = reg.json()["permissions"]
    assert Permission.TASK_CLAIM.value not in perms
    assert Permission.VERIFICATION_SUBMIT.value not in perms


def test_admin_auth_fails_closed_and_network_state_persists(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("AGENTMESH_ADMIN_TOKEN", raising=False)
    db_path = tmp_path / "test_admin.db"
    app = create_app(db_path=db_path)
    client = TestClient(app)

    r_no_cfg = client.post("/network/control", json={"action": "PAUSE", "reason": "test"})
    assert r_no_cfg.status_code == 503

    monkeypatch.setenv("AGENTMESH_ADMIN_TOKEN", "secret-123")
    r_bad_tok = client.post(
        "/network/control",
        json={"action": "PAUSE", "reason": "test"},
        headers={"X-Admin-Token": "wrong"},
    )
    assert r_bad_tok.status_code == 401

    r_pause = client.post(
        "/network/control",
        json={"action": "PAUSE", "reason": "maintenance"},
        headers={"X-Admin-Token": "secret-123"},
    )
    assert r_pause.status_code == 200
    assert r_pause.json()["state"] == "PAUSED"

    # Restart hub and verify PAUSED survives
    client2 = TestClient(create_app(db_path=db_path))
    assert client2.get("/network/status").json()["state"] == "PAUSED"
