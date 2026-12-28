"""Verifier Agent: retrieves task artifacts and independently cross-checks calculations & evidence."""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path
from typing import Any

from agentmesh.agents.base import BaseAgent


class VerifierAgent(BaseAgent):
    def __init__(self, *, fixture_path: Path | str = "data/fixtures/nexora_evidence.json", **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.fixture_path = Path(fixture_path)
        self.pending_verifications: dict[str, str] = {}  # task_id -> contract_id

    def step(self) -> None:
        super().step()
        for task_id, contract_id in list(self.pending_verifications.items()):
            if self._try_verify(task_id, contract_id):
                self.pending_verifications.pop(task_id, None)

    def on_message(self, msg: dict[str, Any]) -> None:
        if msg["message_type"] != "TASK_OFFER":
            return
        task_id = msg["task_id"]
        contract_id = msg["contract_id"]
        ok, reason = self.evaluate_offer(msg)
        if not ok:
            self.signed_message(
                recipient_id=msg["sender_id"],
                message_type="TASK_REJECT",
                task_id=task_id,
                contract_id=contract_id,
                payload={"reason": reason},
            )
            return

        acc = self.signed_message(
            recipient_id=msg["sender_id"],
            message_type="TASK_ACCEPT",
            task_id=task_id,
            contract_id=contract_id,
            payload={"accepted": True},
        )
        if acc.status_code == 200:
            self.pending_verifications[task_id] = contract_id

    def _try_verify(self, task_id: str, contract_id: str) -> bool:
        resp = self.signed_action(f"/tasks/{task_id}/artifacts/query")
        if resp.status_code != 200:
            return False
        artifacts = resp.json().get("artifacts", [])
        by_role = {a["role"]: a["payload"] for a in artifacts}
        if "lead" not in by_role or "analyst" not in by_role:
            return False

        fixture = json.loads(self.fixture_path.read_text(encoding="utf-8"))
        valid_ids = {r["evidence_id"] for r in fixture["records"]}
        analyst_art = by_role["analyst"]
        issues: list[str] = []

        for ref in analyst_art.get("evidence_refs", []):
            if ref not in valid_ids:
                issues.append(f"Unknown evidence reference: {ref}")

        if "ev_005" not in analyst_art.get("contradictions_flagged", []):
            issues.append("Contradictory memo ev_005 was not flagged.")

        calcs = analyst_art.get("calculations", {})
        for metric, spec in fixture["expected_metrics"].items():
            entry = calcs.get(metric)
            val = entry.get("result") if isinstance(entry, dict) else entry
            if val is None:
                issues.append(f"Missing metric: {metric}")
                continue
            try:
                if abs(Decimal(str(val)) - Decimal(str(spec["value"]))) > Decimal(str(spec["tolerance"])):
                    issues.append(f"Metric mismatch for {metric}: {val} != {spec['value']}")
            except Exception:
                issues.append(f"Invalid numeric format for {metric}: {val}")

        verdict = "PASS" if not issues else "FAIL"
        self.signed_message(
            recipient_id="hub",
            message_type="ARTIFACT_SUBMISSION",
            task_id=task_id,
            contract_id=contract_id,
            payload={
                "artifact_type": "verification_report",
                "verdict": verdict,
                "blocking_issues": issues,
                "checked_metrics": list(fixture["expected_metrics"].keys()),
            },
        )
        return True
