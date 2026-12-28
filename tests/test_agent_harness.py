"""In-process autonomous agent harness test (Researcher, Analyst A, Analyst B, Verifier)."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from agentmesh.agents.analyst import AnalystAgent
from agentmesh.agents.researcher import ResearcherAgent
from agentmesh.agents.verifier import VerifierAgent
from agentmesh.api import create_app
from agentmesh.security import generate_keypair, public_key_fingerprint

ADMIN_HEADERS = {"X-Admin-Token": "test-admin-secret"}


def test_autonomous_agent_collaboration_and_bidirectional_fallback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("AGENTMESH_ADMIN_TOKEN", "test-admin-secret")
    db_path = tmp_path / "harness.db"
    fixture_path = Path("data/fixtures/nexora_evidence.json")

    keys = {name: generate_keypair() for name in ("researcher", "analyst_a", "analyst_b", "verifier")}
    allowlist = {
        public_key_fingerprint(keys["researcher"][1]): "lead",
        public_key_fingerprint(keys["analyst_a"][1]): "analyst",
        public_key_fingerprint(keys["analyst_b"][1]): "analyst",
        public_key_fingerprint(keys["verifier"][1]): "verifier",
    }

    app = create_app(db_path=db_path, fixture_path=fixture_path, enrollment_allowlist=allowlist)
    client = TestClient(app)

    researcher = ResearcherAgent(
        display_name="Researcher Lead",
        capabilities=["financial_research", "evidence_extraction", "task_coordination"],
        private_key_b64=keys["researcher"][0],
        public_key_b64=keys["researcher"][1],
        requested_role="lead",
        fixture_path=fixture_path,
        http_client=client,
    )
    analyst_a = AnalystAgent(
        display_name="Analyst A",
        capabilities=["financial_analysis"],
        private_key_b64=keys["analyst_a"][0],
        public_key_b64=keys["analyst_a"][1],
        requested_role="analyst",
        fixture_path=fixture_path,
        min_requester_trust=15.0,
        http_client=client,
    )
    # Analyst B has high requester threshold -> will reject a score-20 Lead, testing fallback!
    analyst_b = AnalystAgent(
        display_name="Analyst B",
        capabilities=["financial_analysis"],
        private_key_b64=keys["analyst_b"][0],
        public_key_b64=keys["analyst_b"][1],
        requested_role="analyst",
        fixture_path=fixture_path,
        min_requester_trust=90.0,
        malicious_mode=True,
        http_client=client,
    )
    verifier = VerifierAgent(
        display_name="Verifier",
        capabilities=["independent_verification"],
        private_key_b64=keys["verifier"][0],
        public_key_b64=keys["verifier"][1],
        requested_role="verifier",
        fixture_path=fixture_path,
        min_requester_trust=15.0,
        http_client=client,
    )

    for ag in (researcher, analyst_a, analyst_b, verifier):
        ag.register()

    task = client.post(
        "/tasks",
        json={"title": "Nexora Autonomous Investigation", "description": "Full autonomous run"},
        headers=ADMIN_HEADERS,
    ).json()
    task_id = task["task_id"]

    # Step agents in round-robin until REVIEW_REQUIRED
    for _ in range(12):
        researcher.step()
        analyst_a.step()
        analyst_b.step()
        verifier.step()
        state = client.get(f"/tasks/{task_id}").json()["task"]["state"]
        if state == "REVIEW_REQUIRED":
            break

    detail = client.get(f"/tasks/{task_id}").json()
    assert detail["task"]["state"] == "REVIEW_REQUIRED"
    assert detail["evaluation"]["overall_passed"] is True

    # Human approves -> COMPLETED and Trust Passports updated
    approve = client.post(
        f"/tasks/{task_id}/control",
        json={"action": "APPROVE", "reason": "All checks verified."},
        headers=ADMIN_HEADERS,
    )
    assert approve.status_code == 200
    assert approve.json()["state"] == "COMPLETED"
    assert client.get(f"/agents/{researcher.agent_id}").json()["profile"]["reputation_score"] == 25.0
    assert client.get(f"/agents/{verifier.agent_id}").json()["profile"]["reputation_score"] == 25.0
