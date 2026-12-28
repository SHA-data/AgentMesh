"""Run a single independent AgentMesh agent process."""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from agentmesh.agents.analyst import AnalystAgent
from agentmesh.agents.researcher import ResearcherAgent
from agentmesh.agents.verifier import VerifierAgent


def main() -> None:
    parser = argparse.ArgumentParser(description="Run an independent AgentMesh agent process.")
    parser.add_argument("--name", required=True, choices=["researcher", "analyst_a", "analyst_b", "verifier"])
    parser.add_argument("--hub-url", default="http://127.0.0.1:8000")
    parser.add_argument("--keys-dir", default=".keys")
    parser.add_argument("--fixture", default="data/fixtures/nexora_evidence.json")
    parser.add_argument("--malicious", action="store_true", help="Enable planted bad-work mode for analyst_b.")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format=f"[{args.name.upper()}] %(message)s")
    key_data = json.loads((Path(args.keys_dir) / f"{args.name}.json").read_text(encoding="utf-8"))

    common = {
        "display_name": key_data["display_name"],
        "capabilities": key_data["capabilities"],
        "private_key_b64": key_data["private_key"],
        "public_key_b64": key_data["public_key"],
        "requested_role": key_data["role"],
        "hub_url": args.hub_url,
    }

    if args.name == "researcher":
        agent = ResearcherAgent(fixture_path=args.fixture, **common)
    elif args.name in ("analyst_a", "analyst_b"):
        agent = AnalystAgent(
            fixture_path=args.fixture,
            malicious_mode=args.malicious or (args.name == "analyst_b"),
            **common,
        )
    else:
        agent = VerifierAgent(fixture_path=args.fixture, **common)

    agent.register()
    agent.run_forever()


if __name__ == "__main__":
    main()
