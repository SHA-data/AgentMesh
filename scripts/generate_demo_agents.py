"""Generate local Ed25519 keypairs for the four demo agents under .keys/."""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from agentmesh.security import derive_agent_id, generate_keypair, public_key_fingerprint

DEMO_SPECS = {
    "researcher": {
        "display_name": "Researcher Lead",
        "role": "lead",
        "capabilities": ["financial_research", "evidence_extraction", "task_coordination"],
    },
    "analyst_a": {
        "display_name": "Analyst A",
        "role": "analyst",
        "capabilities": ["financial_analysis"],
    },
    "analyst_b": {
        "display_name": "Analyst B",
        "role": "analyst",
        "capabilities": ["financial_analysis"],
    },
    "verifier": {
        "display_name": "Verifier",
        "role": "verifier",
        "capabilities": ["independent_verification"],
    },
}


def generate_keys(keys_dir: Path = Path(".keys")) -> dict[str, str]:
    keys_dir.mkdir(parents=True, exist_ok=True)
    allowlist: dict[str, str] = {}

    for name, spec in DEMO_SPECS.items():
        key_file = keys_dir / f"{name}.json"
        if key_file.exists():
            data = json.loads(key_file.read_text(encoding="utf-8"))
        else:
            priv, pub = generate_keypair()
            data = {
                "name": name,
                "agent_id": derive_agent_id(pub),
                "public_key": pub,
                "private_key": priv,
                "display_name": spec["display_name"],
                "role": spec["role"],
                "capabilities": spec["capabilities"],
            }
            key_file.write_text(json.dumps(data, indent=2), encoding="utf-8")

        fp = public_key_fingerprint(data["public_key"])
        allowlist[fp] = spec["role"]

    allowlist_file = keys_dir / "enrollment_allowlist.json"
    allowlist_file.write_text(json.dumps(allowlist, indent=2), encoding="utf-8")
    print(f"Demo agent keys ready in {keys_dir} ({len(DEMO_SPECS)} agents).")
    return allowlist


if __name__ == "__main__":
    generate_keys()
