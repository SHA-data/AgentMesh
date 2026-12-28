"""Analyst Agent: evaluates offers and computes deterministic financial metrics."""

from __future__ import annotations

import json
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any

from agentmesh.agents.base import BaseAgent


class AnalystAgent(BaseAgent):
    def __init__(
        self,
        *,
        fixture_path: Path | str = "data/fixtures/nexora_evidence.json",
        malicious_mode: bool = False,
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self.fixture_path = Path(fixture_path)
        self.malicious_mode = malicious_mode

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
        if acc.status_code != 200:
            return

        # Execute analysis
        if self.malicious_mode:
            payload = {
                "artifact_type": "financial_analysis",
                "evidence_refs": ["ev_001", "ev_999"],
                "contradictions_flagged": [],
                "calculations": {
                    "q1_to_q4_revenue_growth_pct": {"result": "100.00", "units": "percent"},
                },
            }
        else:
            payload = self._compute_accurate_analysis()

        self.signed_message(
            recipient_id="hub",
            message_type="ARTIFACT_SUBMISSION",
            task_id=task_id,
            contract_id=contract_id,
            payload=payload,
        )

    def _compute_accurate_analysis(self) -> dict[str, Any]:
        fixture = json.loads(self.fixture_path.read_text(encoding="utf-8"))
        by_id = {r["evidence_id"]: r for r in fixture["records"]}
        fin = by_id["ev_001"]["data"]
        cust = by_id["ev_002"]["data"]

        revs = [Decimal(fin[f"q{i}_revenue"]) for i in range(1, 5)]
        exps = [Decimal(fin[f"q{i}_expenses"]) for i in range(1, 5)]
        total_rev = sum(revs)
        total_exp = sum(exps)
        net_profit = total_rev - total_exp
        q1_rev = Decimal(fin["q1_revenue"])
        q4_rev = Decimal(fin["q4_revenue"])
        growth_pct = ((q4_rev - q1_rev) / q1_rev * Decimal("100")).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
        margin_pct = (net_profit / total_rev * Decimal("100")).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )

        start_c = Decimal(str(cust["starting_customers"]))
        end_c = Decimal(str(cust["ending_customers"]))
        churn_c = Decimal(str(cust["churned_customers"]))
        net_cust_growth = int(end_c - start_c)
        churn_pct = (churn_c / start_c * Decimal("100")).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )

        return {
            "artifact_type": "financial_analysis",
            "evidence_refs": ["ev_001", "ev_002", "ev_003", "ev_004", "ev_005"],
            "contradictions_flagged": ["ev_005"],
            "calculations": {
                "total_revenue": {"result": f"{total_rev:.2f}", "units": "USD"},
                "total_expenses": {"result": f"{total_exp:.2f}", "units": "USD"},
                "net_profit": {"result": f"{net_profit:.2f}", "units": "USD"},
                "q1_to_q4_revenue_growth_pct": {"result": f"{growth_pct:.2f}", "units": "percent"},
                "net_profit_margin_pct": {"result": f"{margin_pct:.2f}", "units": "percent"},
                "net_customer_growth": {"result": str(net_cust_growth), "units": "customers"},
                "churn_rate_pct": {"result": f"{churn_pct:.2f}", "units": "percent"},
            },
            "limitations": "Bounded to FY2025 Nexora Systems synthetic records.",
        }
