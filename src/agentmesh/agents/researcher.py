"""Researcher / Lead Agent: discovers open tasks, claims, extracts evidence, recruits peers."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from agentmesh.agents.base import BaseAgent


class ResearcherAgent(BaseAgent):
    def __init__(self, *, fixture_path: Path | str = "data/fixtures/nexora_evidence.json", **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.fixture_path = Path(fixture_path)
        self.active_tasks: dict[str, dict[str, Any]] = {}

    def step(self) -> None:
        super().step()

        # 1. Look for open tasks if not currently leading one
        if not self.active_tasks:
            resp = self.signed_action("/tasks/open/query")
            if resp.status_code == 200:
                tasks = resp.json()
                if tasks:
                    task = tasks[0]
                    tid = task["task_id"]
                    claim_resp = self.signed_action(f"/tasks/{tid}/claim")
                    if claim_resp.status_code == 200:
                        self._start_lead_workflow(tid)
                        return

        # 2. Progress active tasks (e.g., check if verifier still needs recruitment)
        for tid, state in list(self.active_tasks.items()):
            self._advance_task(tid, state)

    def _start_lead_workflow(self, task_id: str) -> None:
        detail = self.client.get(self._url(f"/tasks/{task_id}")).json()
        lead_ctr = next(c["contract_id"] for c in detail["contracts"] if c["role"] == "lead")

        fixture = json.loads(self.fixture_path.read_text(encoding="utf-8"))
        evidence_refs = [r["evidence_id"] for r in fixture["records"]]
        contradictions = [r["evidence_id"] for r in fixture["records"] if r.get("is_contradictory")]

        # Submit Lead's evidence_pack artifact
        self.signed_message(
            recipient_id="hub",
            message_type="ARTIFACT_SUBMISSION",
            task_id=task_id,
            contract_id=lead_ctr,
            payload={
                "artifact_type": "evidence_pack",
                "company": fixture["company"],
                "evidence_refs": evidence_refs,
                "contradictions_flagged": contradictions,
                "records": fixture["records"],
            },
        )

        # Discover & recruit Analyst
        analyst_id = self._discover_and_offer(
            task_id=task_id,
            capability="financial_analysis",
            role="analyst",
            artifact_type="financial_analysis",
            excluded=[],
        )
        self.active_tasks[task_id] = {
            "analyst_offered": analyst_id,
            "analyst_excluded": [analyst_id] if analyst_id else [],
            "verifier_offered": None,
            "verifier_excluded": [],
            "done": False,
        }

    def _discover_and_offer(
        self,
        *,
        task_id: str,
        capability: str,
        role: str,
        artifact_type: str,
        excluded: list[str],
    ) -> str | None:
        if len(excluded) >= 3:
            return None
        disc_resp = self.signed_action(
            "/discovery/query",
            {
                "task_id": task_id,
                "required_capability": capability,
                "excluded_agent_ids": excluded,
            },
        )
        if disc_resp.status_code != 200:
            return None
        candidates = disc_resp.json().get("candidates", [])
        if not candidates:
            return None

        chosen = candidates[0]["agent_id"]
        offer_resp = self.signed_message(
            recipient_id=chosen,
            message_type="TASK_OFFER",
            task_id=task_id,
            payload={
                "role": role,
                "required_capability": capability,
                "artifact_type": artifact_type,
                "scope": {
                    "dataset_ref": "nexora_2025_v1",
                    "allowed_evidence_ids": ["ev_001", "ev_002", "ev_003", "ev_004", "ev_005"],
                },
                "ttl_seconds": 300,
            },
        )
        if offer_resp.status_code == 200:
            return chosen
        return None

    def _advance_task(self, task_id: str, state: dict[str, Any]) -> None:
        detail = self.client.get(self._url(f"/tasks/{task_id}")).json()
        t_state = detail["task"]["state"]
        if t_state in ("REVIEW_REQUIRED", "COMPLETED", "FAILED", "REJECTED", "STOPPED"):
            state["done"] = True
            self.active_tasks.pop(task_id, None)
            return

        contracts = detail["contracts"]
        analyst_ctrs = [c for c in contracts if c["role"] == "analyst"]
        verifier_ctrs = [c for c in contracts if c["role"] == "verifier"]

        # Fallback if analyst rejected or expired
        if analyst_ctrs and all(c["status"] in ("REJECTED", "EXPIRED") for c in analyst_ctrs):
            new_an = self._discover_and_offer(
                task_id=task_id,
                capability="financial_analysis",
                role="analyst",
                artifact_type="financial_analysis",
                excluded=state["analyst_excluded"],
            )
            if new_an:
                state["analyst_excluded"].append(new_an)

        # Once analyst has submitted or accepted, recruit Verifier if not yet offered
        if not verifier_ctrs and any(c["status"] in ("ACCEPTED", "SUBMITTED") for c in analyst_ctrs):
            ver_id = self._discover_and_offer(
                task_id=task_id,
                capability="independent_verification",
                role="verifier",
                artifact_type="verification_report",
                excluded=state["verifier_excluded"],
            )
            if ver_id:
                state["verifier_excluded"].append(ver_id)
                state["verifier_offered"] = ver_id
