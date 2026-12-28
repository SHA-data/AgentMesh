"""Execute live security attack demonstrations against a running AgentMesh Hub."""

from __future__ import annotations

import argparse
import json
import os
import sys
import uuid
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from agentmesh.security import format_utc, generate_nonce, sign_payload_dict


def run_attacks(hub_url: str, admin_token: str, keys_dir: Path = Path(".keys")) -> dict[str, dict]:
    client = httpx.Client(base_url=hub_url.rstrip("/"), timeout=10.0)
    analyst_a = json.loads((keys_dir / "analyst_a.json").read_text(encoding="utf-8"))
    analyst_b = json.loads((keys_dir / "analyst_b.json").read_text(encoding="utf-8"))
    lead = json.loads((keys_dir / "researcher.json").read_text(encoding="utf-8"))
    results: dict[str, dict] = {}

    # 1. Impersonation Attack: Analyst B signs a message claiming sender_id = Analyst A
    forged = {
        "protocol_version": "1.0",
        "message_id": f"msg_{uuid.uuid4().hex[:12]}",
        "sender_id": analyst_a["agent_id"],
        "recipient_id": "hub",
        "message_type": "TASK_FAILED",
        "task_id": None,
        "contract_id": None,
        "review_target_id": None,
        "timestamp": format_utc(),
        "nonce": generate_nonce(),
        "payload": {"reason": "Forged failure"},
    }
    forged["signature"] = sign_payload_dict(forged, analyst_b["private_key"])
    r_imp = client.post("/messages", json=forged)
    results["impersonation"] = {"status_code": r_imp.status_code, "body": r_imp.json()}

    # 2. Replay Attack: Send a signed discovery request twice with the same nonce
    fixed_nonce = generate_nonce()
    disc_req = {
        "sender_id": lead["agent_id"],
        "method": "POST",
        "path": "/discovery/query",
        "query": "",
        "timestamp": format_utc(),
        "nonce": fixed_nonce,
        "payload": {"task_id": "demo_replay", "required_capability": "financial_analysis"},
    }
    disc_req["signature"] = sign_payload_dict(disc_req, lead["private_key"])
    r1 = client.post("/discovery/query", json=disc_req)
    r2 = client.post("/discovery/query", json=disc_req)
    results["replay"] = {
        "first_status": r1.status_code,
        "replay_status": r2.status_code,
        "replay_body": r2.json(),
    }

    # 3. Fake Review Attack: Self-review attempt
    self_rev = {
        "protocol_version": "1.0",
        "message_id": f"msg_{uuid.uuid4().hex[:12]}",
        "sender_id": analyst_a["agent_id"],
        "recipient_id": "hub",
        "message_type": "PEER_REVIEW",
        "task_id": "nonexistent_task",
        "contract_id": "nonexistent_contract",
        "review_target_id": analyst_a["agent_id"],
        "timestamp": format_utc(),
        "nonce": generate_nonce(),
        "payload": {"comment": "Self-inflating review"},
    }
    self_rev["signature"] = sign_payload_dict(self_rev, analyst_a["private_key"])
    r_rev = client.post("/messages", json=self_rev)
    results["fake_review_self"] = {"status_code": r_rev.status_code, "body": r_rev.json()}

    print(json.dumps(results, indent=2))
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--hub-url", default="http://127.0.0.1:8000")
    parser.add_argument("--admin-token", default=os.environ.get("AGENTMESH_ADMIN_TOKEN", "dev-admin-token"))
    args = parser.parse_args()
    run_attacks(args.hub_url, args.admin_token)
