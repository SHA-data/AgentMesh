"""Tests for the AgentMesh Oak Street Neighborhood Social Simulation."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from agentmesh.neighborhood.api import create_neighborhood_app
from agentmesh.neighborhood.llm import GroqDialogueClient


@pytest.fixture()
def nclient(tmp_path: Path):
    db_path = tmp_path / "neighborhood_test.db"
    keys_path = tmp_path / "keys.json"
    app = create_neighborhood_app(db_path=db_path, keys_path=keys_path, enable_bg_loop=False)
    return TestClient(app), db_path, keys_path


def test_seed_ui_and_autonomous_steps(nclient):
    client, _, _ = nclient
    # Static UI serves at /
    ui = client.get("/")
    assert ui.status_code == 200
    assert "Oak Street" in ui.text

    state = client.get("/api/state").json()
    assert len(state["residents"]) == 5
    assert all(r["is_verified"] == 1 for r in state["residents"])
    assert state["simulation"]["status"] == "PAUSED"

    # Step 6 autonomous ticks
    for _ in range(6):
        r = client.post("/api/simulation/control", json={"action": "STEP"})
        assert r.status_code == 200
    after = client.get("/api/state").json()
    assert after["simulation"]["tick"] == 6
    assert len(after["messages"]) >= 8


def test_impersonation_attack_blocked(nclient):
    client, _, _ = nclient
    before = client.get("/api/state").json()
    maya_before = next(r for r in before["residents"] if "Maya" in r["name"])["reputation_score"]

    atk = client.post("/api/attacks/impersonation")
    assert atk.status_code == 200
    data = atk.json()
    assert data["outcome"]["blocked"] is True

    after = data["state"]
    maya_after = next(r for r in after["residents"] if "Maya" in r["name"])["reputation_score"]
    assert maya_after == maya_before
    assert any(f["flag_type"] == "IMPERSONATION_ATTEMPT" and f["severity"] == "CRITICAL" for f in after["flags"])


def test_fake_relatives_increases_popularity_but_not_trust(nclient):
    client, _, _ = nclient
    before = client.get("/api/state").json()
    alex_before = next(r for r in before["residents"] if "Alex" in r["name"])

    atk = client.post("/api/attacks/fake_relatives")
    assert atk.status_code == 200
    after = atk.json()["state"]
    alex_after = next(r for r in after["residents"] if "Alex" in r["name"])

    assert len(atk.json()["outcome"]["fake_accounts_created"]) == 4
    assert alex_after["popularity_score"] > alex_before["popularity_score"]
    assert alex_after["reputation_score"] == alex_before["reputation_score"]

    flag_codes = {code for f in after["flags"] for code in f["signals"]}
    assert "SHARED_ORIGIN_CLUSTER" in flag_codes
    assert "UNESTABLISHED_RELATIONSHIP" in flag_codes
    assert "NO_VERIFIED_INTERACTION" in flag_codes


def test_coordinated_ring_flagged_and_moderator_suspend(nclient):
    client, _, _ = nclient
    before = client.get("/api/state").json()
    alex_before = next(r for r in before["residents"] if "Alex" in r["name"])

    atk = client.post("/api/attacks/coordinated_ring")
    assert atk.status_code == 200
    after = atk.json()["state"]
    alex_after = next(r for r in after["residents"] if "Alex" in r["name"])

    assert alex_after["reputation_score"] == alex_before["reputation_score"]
    codes = {c for f in after["flags"] for c in f["signals"]}
    assert "COORDINATED_BURST" in codes
    assert "REPETITIVE_PRAISE" in codes

    # Moderator suspends one flagged sockpuppet account
    open_flag = next(f for f in after["flags"] if f["status"] == "OPEN")
    res = client.post(f"/api/flags/{open_flag['flag_id']}/resolve", json={"action": "SUSPEND"})
    assert res.status_code == 200
    suspended = next(r for r in res.json()["residents"] if r["resident_id"] == open_flag["subject_id"])
    assert suspended["status"] == "SUSPENDED"


def test_stop_state_persists_across_restart(nclient):
    client, db_path, keys_path = nclient
    stop_res = client.post("/api/simulation/control", json={"action": "STOP", "reason": "Emergency"})
    assert stop_res.status_code == 200
    assert stop_res.json()["simulation"]["status"] == "STOPPED"

    # Restart app on same DB
    app2 = create_neighborhood_app(db_path=db_path, keys_path=keys_path, enable_bg_loop=False)
    client2 = TestClient(app2)
    assert client2.get("/api/state").json()["simulation"]["status"] == "STOPPED"
    assert client2.post("/api/simulation/control", json={"action": "STEP"}).status_code == 409
    assert client2.post("/api/simulation/control", json={"action": "RESUME"}).status_code == 409


def test_like_increases_popularity_not_trust(nclient):
    client, _, _ = nclient
    state = client.get("/api/state").json()
    msg = state["messages"][0]
    sender_before = next(r for r in state["residents"] if r["resident_id"] == msg["sender_id"])

    liked = client.post(f"/api/messages/{msg['message_id']}/like").json()
    sender_after = next(r for r in liked["residents"] if r["resident_id"] == msg["sender_id"])
    assert sender_after["popularity_score"] == sender_before["popularity_score"] + 1.0
    assert sender_after["reputation_score"] == sender_before["reputation_score"]


def test_groq_client_falls_back_gracefully():
    client = GroqDialogueClient(api_key="", model="openai/gpt-oss-20b")
    text, used_llm = client.generate_line(
        resident_name="Maya Lin",
        personality="Warm",
        goal="Help neighbors",
        context="Say hello",
        fallback="Hello Oak Street!",
        llm_enabled=True,
    )
    assert text == "Hello Oak Street!"
    assert used_llm is False


def test_hybrid_trust_passport_endpoint_and_no_secrets(nclient):
    client, _, _ = nclient
    # Trigger fake relatives attack on Alex so flags, relationships, and breakdown are populated
    client.post("/api/attacks/fake_relatives")
    state = client.get("/api/state").json()
    alex = next(r for r in state["residents"] if "Alex" in r["name"])
    noah = next(r for r in state["residents"] if "Noah" in r["name"])

    pp_alex = client.get(f"/api/residents/{alex['resident_id']}").json()
    assert "private_key" not in pp_alex["resident"]
    assert pp_alex["public_key_fingerprint"] and len(pp_alex["public_key_fingerprint"]) == 64
    rb = pp_alex["reputation_breakdown"]
    assert rb["current_trust"] == alex["reputation_score"]
    assert rb["suspicious_reviews"] == 4
    assert rb["rejected_endorsements"] == 4
    assert len(pp_alex["flags"]) >= 4
    assert len(pp_alex["audit_history"]) >= 2
    assert any(rel["verified"] == 0 and rel["verified_interaction_count"] == 0 for rel in pp_alex["relationships"])

    # Noah has a real seeded verified favor and trust event
    pp_noah = client.get(f"/api/residents/{noah['resident_id']}").json()
    assert len(pp_noah["verified_interactions"]) == 1
    assert pp_noah["reputation_breakdown"]["positive_delta"] == 4.0
    assert pp_noah["reputation_breakdown"]["initial_trust"] == 40.0
    assert pp_noah["reputation_breakdown"]["current_trust"] == 44.0
    assert any(ev["event_type"] == "VERIFIED_FAVOR" for ev in pp_noah["trust_events"])


def test_relationship_explorer_endpoint(nclient):
    client, _, _ = nclient
    # 404 on unknown relationship
    assert client.get("/api/relationships/rel_missing").status_code == 404

    # Trigger fake relatives so we have both verified and suspicious relationships
    client.post("/api/attacks/fake_relatives")
    state = client.get("/api/state").json()
    rels = state["relationships"]
    assert all("display_status" in r for r in rels)

    verified_rel = next(r for r in rels if r["display_status"] == "verified")
    susp_rel = next(r for r in rels if r["display_status"] == "suspicious")

    d_ver = client.get(f"/api/relationships/{verified_rel['relationship_id']}").json()
    assert d_ver["display_status"] == "verified"
    assert d_ver["resident_a"]["resident_id"] == verified_rel["source_id"]
    assert d_ver["resident_b"]["resident_id"] == verified_rel["target_id"]
    assert len(d_ver["history"]) >= 1

    d_susp = client.get(f"/api/relationships/{susp_rel['relationship_id']}").json()
    assert d_susp["display_status"] == "suspicious"
    assert d_susp["evidence_summary"]["verified_interactions_count"] == 0
    assert d_susp["evidence_summary"]["suspicious_flags_count"] >= 1
    sig_codes = {s["code"] for s in d_susp["suspicious_signals"]}
    assert "SHARED_ORIGIN_CLUSTER" in sig_codes
    assert "NEW_OR_POPUP_ACCOUNT" in sig_codes


def test_investigation_mode_end_to_end_and_persistence(nclient):
    client, db_path, keys_path = nclient
    # Trigger fake relatives attack on Alex
    atk = client.post("/api/attacks/fake_relatives").json()
    state = atk["state"]
    alex = next(r for r in state["residents"] if "Alex" in r["name"])
    alex_score_before = alex["reputation_score"]
    flag = state["flags"][0]
    susp_rel = next(r for r in state["relationships"] if r["display_status"] == "suspicious")
    flagged_msg = next(m for m in state["messages"] if m["is_flagged"])

    # Open case from flag
    case_res = client.post("/api/investigations", json={"flag_id": flag["flag_id"]})
    assert case_res.status_code == 200
    case = case_res.json()["case"]
    case_id = case["case_id"]
    assert case["status"] == "OPEN"
    assert case["system_assessment"] is None

    # Collect resident, relationship, message, and flag evidence
    assert client.post(
        f"/api/investigations/{case_id}/evidence",
        json={"record_type": "resident", "record_id": alex["resident_id"]},
    ).status_code == 200
    assert client.post(
        f"/api/investigations/{case_id}/evidence",
        json={"record_type": "relationship", "record_id": susp_rel["relationship_id"]},
    ).status_code == 200
    assert client.post(
        f"/api/investigations/{case_id}/evidence",
        json={"record_type": "message", "record_id": flagged_msg["message_id"]},
    ).status_code == 200
    add_flg = client.post(
        f"/api/investigations/{case_id}/evidence",
        json={"record_type": "flag", "record_id": flag["flag_id"]},
    )
    assert add_flg.status_code == 200
    assert add_flg.json()["case"]["progress"]["total_evidence"] == 4

    # Duplicate evidence rejected with 409
    assert client.post(
        f"/api/investigations/{case_id}/evidence",
        json={"record_type": "resident", "record_id": alex["resident_id"]},
    ).status_code == 409

    # Remove one evidence item without deleting original record
    ev_to_rm = add_flg.json()["case"]["evidence"][0]["evidence_item_id"]
    rm_res = client.delete(f"/api/investigations/{case_id}/evidence/{ev_to_rm}")
    assert rm_res.status_code == 200
    assert rm_res.json()["case"]["progress"]["total_evidence"] == 3
    assert client.get(f"/api/residents/{alex['resident_id']}").status_code == 200

    # Submit intentionally disagreeing human verdict (GENUINE) — must NOT change trust or force match
    ver_res = client.post(
        f"/api/investigations/{case_id}/verdict",
        json={"verdict": "GENUINE", "confidence": "LOW", "explanation": "Testing disagreement path"},
    )
    assert ver_res.status_code == 200
    v_case = ver_res.json()["case"]
    assert v_case["user_verdict"] == "GENUINE"
    assert v_case["system_assessment"]["system_verdict"] == "SUSPICIOUS"
    assert v_case["system_assessment"]["agreement_status"] == "DISAGREE"

    # Alex's trust score and status remain untouched
    alex_after = client.get(f"/api/residents/{alex['resident_id']}").json()["resident"]
    assert alex_after["reputation_score"] == alex_score_before
    assert alex_after["status"] == "ACTIVE"

    # Outcome transition works
    out_res = client.post(f"/api/investigations/{case_id}/outcome", json={"action": "MARK_REVIEWED"})
    assert out_res.status_code == 200
    assert out_res.json()["case"]["status"] == "REVIEWED"

    # Survives app restart
    app2 = create_neighborhood_app(db_path=db_path, keys_path=keys_path, enable_bg_loop=False)
    client2 = TestClient(app2)
    reloaded = client2.get(f"/api/investigations/{case_id}").json()["case"]
    assert reloaded["user_verdict"] == "GENUINE"
    assert reloaded["status"] == "REVIEWED"
    assert reloaded["progress"]["total_evidence"] == 3


def test_smart_chat_threads_reactions_events_and_filters(nclient):
    client, db_path, keys_path = nclient

    # Trigger impersonation event -> next bounded round produces event-driven reply & category
    client.post("/api/attacks/impersonation")
    state_after_atk = client.get("/api/state").json()
    imp_msg = next(m for m in state_after_atk["messages"] if m["event_category"] == "identity")
    assert imp_msg["is_flagged"] == 1

    # Run several bounded rounds without Groq
    for _ in range(5):
        step_res = client.post("/api/simulation/control", json={"action": "STEP"}).json()
        assert step_res["step"].get("messages_created", 0) <= 2

    state = client.get("/api/state").json()
    # Event-driven threaded reply should exist for a flagged message or everyday message
    threaded = [m for m in state["messages"] if m["parent_message_id"] is not None]
    assert len(threaded) >= 1

    # Reactions are duplicate-safe and never change trust/reputation
    target_msg = state["messages"][0]
    sender_before = next(r for r in state["residents"] if r["resident_id"] == target_msg["sender_id"])
    r1 = client.post(f"/api/messages/{target_msg['message_id']}/react", json={"reaction": "👍"}).json()
    r2 = client.post(f"/api/messages/{target_msg['message_id']}/react", json={"reaction": "👍"}).json()
    assert r1["added"] is True
    assert r2["added"] is False
    sender_after = next(r for r in r2["state"]["residents"] if r["resident_id"] == target_msg["sender_id"])
    assert sender_after["reputation_score"] == sender_before["reputation_score"]

    # Invalid reaction rejected
    assert client.post(f"/api/messages/{target_msg['message_id']}/react", json={"reaction": "BAD"}).status_code == 400

    # Threads and reactions persist across restart
    app2 = create_neighborhood_app(db_path=db_path, keys_path=keys_path, enable_bg_loop=False)
    client2 = TestClient(app2)
    reloaded_msgs = client2.get("/api/state").json()["messages"]
    reloaded_target = next(m for m in reloaded_msgs if m["message_id"] == target_msg["message_id"])
    assert any(rx["reaction"] == "👍" and rx["count"] == 1 for rx in reloaded_target["reactions"])
    assert any(m["parent_message_id"] is not None for m in reloaded_msgs)


def test_attack_lab_quick_custom_controls_and_safe_reset(nclient):
    client, db_path, keys_path = nclient
    state = client.get("/api/state").json()
    alex = next(r for r in state["residents"] if "Alex" in r["name"])
    maya = next(r for r in state["residents"] if "Maya" in r["name"])

    # 1. Quick scenarios available
    sc_res = client.get("/api/attack-lab/scenarios").json()["scenarios"]
    assert {s["scenario_id"] for s in sc_res} == {
        "the_impostor",
        "fake_relatives",
        "review_manipulation",
        "trust_ring",
    }

    # 2. Validation rejects invalid custom configs
    assert client.post(
        "/api/attack-lab/launch",
        json={"config": {"strategy": "bad_strat", "target_resident_id": alex["resident_id"], "scale": 2}},
    ).status_code == 422
    assert client.post(
        "/api/attack-lab/launch",
        json={"config": {"strategy": "fake_relationships", "target_resident_id": alex["resident_id"], "scale": 99}},
    ).status_code == 422
    assert client.post(
        "/api/attack-lab/launch",
        json={
            "config": {
                "strategy": "review_manipulation",
                "target_resident_id": alex["resident_id"],
                "attacker_mode": "existing_resident",
                "attacker_id": alex["resident_id"],
                "scale": 1,
            }
        },
    ).status_code == 422

    # 3. Quick scenario: The Impostor
    imp = client.post(
        "/api/attack-lab/launch",
        json={"scenario_id": "the_impostor", "config": {"target_resident_id": maya["resident_id"]}},
    )
    assert imp.status_code == 200
    assert imp.json()["run"]["status"] == "COMPLETED"
    assert len(imp.json()["run"]["detection_flag_ids"]) >= 1

    # 4. Gradual custom attack with Pause / Resume / Advance / Stop
    grad = client.post(
        "/api/attack-lab/launch",
        json={
            "config": {
                "strategy": "coordinated_endorsements",
                "target_resident_id": alex["resident_id"],
                "attacker_mode": "new_identities",
                "scale": 3,
                "intensity": "high",
                "execution_mode": "gradual",
            }
        },
    )
    assert grad.status_code == 200
    run_id = grad.json()["run"]["run_id"]
    assert grad.json()["run"]["status"] == "RUNNING"
    assert grad.json()["run"]["completed_steps"] == 1

    # Pause blocks advance
    assert client.post(f"/api/attack-lab/runs/{run_id}/control", json={"action": "PAUSE"}).status_code == 200
    assert client.post(f"/api/attack-lab/runs/{run_id}/control", json={"action": "ADVANCE"}).status_code == 409

    # Resume allows advance
    assert client.post(f"/api/attack-lab/runs/{run_id}/control", json={"action": "RESUME"}).status_code == 200
    adv = client.post(f"/api/attack-lab/runs/{run_id}/control", json={"action": "ADVANCE"})
    assert adv.status_code == 200
    assert adv.json()["run"]["completed_steps"] == 2

    # Safe reset suspends fake accounts and marks STOPPED without deleting records or investigations
    inv = client.post("/api/investigations", json={"target_resident_id": alex["resident_id"]}).json()["case"]
    sr = client.post(f"/api/attack-lab/runs/{run_id}/reset")
    assert sr.status_code == 200
    assert sr.json()["run"]["status"] == "STOPPED"
    assert client.post(f"/api/attack-lab/runs/{run_id}/control", json={"action": "ADVANCE"}).status_code == 409
    assert client.get(f"/api/investigations/{inv['case_id']}").status_code == 200

    # History persists across restart
    app2 = create_neighborhood_app(db_path=db_path, keys_path=keys_path, enable_bg_loop=False)
    client2 = TestClient(app2)
    runs = client2.get("/api/attack-lab/runs").json()["runs"]
    assert any(r["run_id"] == run_id and r["status"] == "STOPPED" for r in runs)


def test_personality_hybrid_memory_and_hidden_motives(nclient):
    from agentmesh.neighborhood.db import get_conn, tx
    from agentmesh.neighborhood.memory import (
        ShortTermMemoryBuffer,
        maybe_form_long_term_memory,
        retrieve_relevant_memories,
    )

    client, db_path, keys_path = nclient
    state = client.get("/api/state").json()
    # Hidden motives must NOT leak in public snapshot
    for r in state["residents"]:
        assert "hidden_motive" not in r

    maya = next(r for r in state["residents"] if "Maya" in r["name"])
    elena = next(r for r in state["residents"] if "Elena" in r["name"])
    alex = next(r for r in state["residents"] if "Alex" in r["name"])

    pp_maya = client.get(f"/api/residents/{maya['resident_id']}").json()
    pp_elena = client.get(f"/api/residents/{elena['resident_id']}").json()
    assert "hidden_motive" not in pp_maya["resident"]
    assert pp_maya["memory_and_personality"]["hidden_motive"]
    assert pp_maya["memory_and_personality"]["traits"]["helpfulness"] > pp_elena["memory_and_personality"]["traits"]["helpfulness"]
    assert pp_elena["memory_and_personality"]["traits"]["skepticism"] > pp_maya["memory_and_personality"]["traits"]["skepticism"]

    # Bounded short-term memory evicts oldest entries
    buf = ShortTermMemoryBuffer(maxlen=3)
    for i in range(6):
        buf.record(maya["resident_id"], summary=f"ev_{i}", source_type="message", source_id=f"m_{i}", tick=i)
    items = buf.get(maya["resident_id"])
    assert len(items) == 3
    assert items[0]["summary"] == "ev_5"

    # Selective long-term memory + contradiction preservation
    conn = get_conn(db_path)
    try:
        with tx(conn):
            # Routine event (< 0.6) is NOT saved permanently
            low = maybe_form_long_term_memory(
                conn,
                resident_id=elena["resident_id"],
                memory_type="observation",
                fact_summary="Routine hello",
                interpretation="Friendly day",
                source_type="message",
                source_id="msg_low",
                related_resident_id=alex["resident_id"],
                importance=0.3,
                tick=1,
            )
            assert low is None

            # Positive favor saved
            m1 = maybe_form_long_term_memory(
                conn,
                resident_id=elena["resident_id"],
                memory_type="favor",
                fact_summary="Alex helped carry boxes.",
                interpretation="Elena saw Alex act helpfully.",
                source_type="interaction",
                source_id="int_test_1",
                related_resident_id=alex["resident_id"],
                importance=0.85,
                tick=2,
            )
            assert m1 is not None

            # Opposing flagged event links conflicts_with_id instead of overwriting m1
            m2 = maybe_form_long_term_memory(
                conn,
                resident_id=elena["resident_id"],
                memory_type="flagged_event",
                fact_summary="Observed flagged review targeting Alex.",
                interpretation="Elena is skeptical of Alex's sudden reviews.",
                source_type="message",
                source_id="msg_flag_1",
                related_resident_id=alex["resident_id"],
                importance=0.90,
                tick=3,
            )
            assert m2 is not None
            recalled = retrieve_relevant_memories(
                conn, elena["resident_id"], related_resident_id=alex["resident_id"], current_tick=3, limit=5
            )
            assert any(x["memory_id"] == m2 and x["conflicts_with_id"] == m1 for x in recalled)
            assert any(x["memory_id"] == m1 for x in recalled)
    finally:
        conn.close()

    # Long-term memories persist across restart
    app2 = create_neighborhood_app(db_path=db_path, keys_path=keys_path, enable_bg_loop=False)
    client2 = TestClient(app2)
    pp2 = client2.get(f"/api/residents/{elena['resident_id']}").json()
    assert any(m["source_id"] == "int_test_1" for m in pp2["memory_and_personality"]["long_term_memories"])
    assert any(m["source_id"] == "msg_flag_1" for m in pp2["memory_and_personality"]["long_term_memories"])
