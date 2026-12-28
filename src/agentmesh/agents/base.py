"""BaseAgent runtime: registration, signed HTTP, inbox polling, bidirectional trust, and ACK."""

from __future__ import annotations

import logging
import time
import uuid
from typing import Any

import httpx

from agentmesh.security import (
    derive_agent_id,
    format_utc,
    generate_nonce,
    sign_bytes,
    sign_payload_dict,
)

logger = logging.getLogger(__name__)


class BaseAgent:
    def __init__(
        self,
        *,
        display_name: str,
        capabilities: list[str],
        private_key_b64: str,
        public_key_b64: str,
        hub_url: str = "http://127.0.0.1:8000",
        requested_role: str | None = None,
        min_requester_trust: float = 15.0,
        http_client: Any | None = None,
    ) -> None:
        self.display_name = display_name
        self.capabilities = capabilities
        self.private_key_b64 = private_key_b64
        self.public_key_b64 = public_key_b64
        self.agent_id = derive_agent_id(public_key_b64)
        self.hub_url = hub_url.rstrip("/")
        self.requested_role = requested_role
        self.min_requester_trust = min_requester_trust
        self.client = http_client or httpx.Client(base_url=self.hub_url, timeout=10.0)
        self.busy = False
        self.handled_messages: set[str] = set()

    def _url(self, path: str) -> str:
        return path

    def register(self) -> dict[str, Any]:
        chg_resp = self.client.post(
            self._url("/auth/challenge"),
            json={"public_key": self.public_key_b64, "attempt_id": f"att_{uuid.uuid4().hex[:8]}"},
        )
        chg_resp.raise_for_status()
        chg = chg_resp.json()
        sig = sign_bytes(chg["challenge_value"].encode("utf-8"), self.private_key_b64)
        reg_resp = self.client.post(
            self._url("/agents/register"),
            json={
                "public_key": self.public_key_b64,
                "display_name": self.display_name,
                "owner_label": "demo_team",
                "capabilities": self.capabilities,
                "requested_role": self.requested_role,
                "challenge_id": chg["challenge_id"],
                "challenge_signature": sig,
            },
        )
        if reg_resp.status_code == 409:
            # Already registered
            return self.client.get(self._url(f"/agents/{self.agent_id}")).json()["profile"]
        reg_resp.raise_for_status()
        return reg_resp.json()

    def signed_action(self, path: str, payload: dict[str, Any] | None = None) -> httpx.Response:
        body = {
            "sender_id": self.agent_id,
            "method": "POST",
            "path": path,
            "query": "",
            "timestamp": format_utc(),
            "nonce": generate_nonce(),
            "payload": payload or {},
        }
        body["signature"] = sign_payload_dict(body, self.private_key_b64)
        return self.client.post(self._url(path), json=body)

    def signed_message(
        self,
        *,
        recipient_id: str,
        message_type: str,
        task_id: str | None = None,
        contract_id: str | None = None,
        review_target_id: str | None = None,
        payload: dict[str, Any] | None = None,
    ) -> httpx.Response:
        env = {
            "protocol_version": "1.0",
            "message_id": f"msg_{uuid.uuid4().hex[:14]}",
            "sender_id": self.agent_id,
            "recipient_id": recipient_id,
            "message_type": message_type,
            "task_id": task_id,
            "contract_id": contract_id,
            "review_target_id": review_target_id,
            "timestamp": format_utc(),
            "nonce": generate_nonce(),
            "payload": payload or {},
        }
        env["signature"] = sign_payload_dict(env, self.private_key_b64)
        return self.client.post(self._url("/messages"), json=env)

    def poll_inbox(self) -> list[dict[str, Any]]:
        resp = self.signed_action("/agents/me/inbox/poll")
        if resp.status_code != 200:
            return []
        return resp.json().get("messages", [])

    def ack_message(self, message_id: str) -> None:
        resp = self.signed_action(f"/messages/{message_id}/ack")
        if resp.status_code == 200:
            self.handled_messages.add(message_id)

    def evaluate_offer(self, msg: dict[str, Any]) -> tuple[bool, str]:
        """Bidirectional trust check before accepting an offer."""
        if self.busy:
            return False, "AGENT_BUSY"
        payload = msg.get("payload", {})
        req_cap = payload.get("required_capability")
        if req_cap not in self.capabilities:
            return False, "CAPABILITY_MISMATCH"
        if not isinstance(payload.get("scope"), dict):
            return False, "SCOPE_UNACCEPTABLE"

        sender_id = msg["sender_id"]
        passport_resp = self.client.get(self._url(f"/agents/{sender_id}"))
        if passport_resp.status_code != 200:
            return False, "REQUESTER_UNKNOWN"
        profile = passport_resp.json()["profile"]
        if profile["status"] != "ACTIVE":
            return False, "REQUESTER_INACTIVE"
        if float(profile["reputation_score"]) < self.min_requester_trust:
            return False, "REQUESTER_TRUST_TOO_LOW"
        return True, "OK"

    def step(self) -> None:
        """Execute one polling/decision cycle (override in subclasses)."""
        for msg in self.poll_inbox():
            mid = msg["message_id"]
            if mid in self.handled_messages:
                self.ack_message(mid)
                continue
            self.on_message(msg)
            self.ack_message(mid)

    def on_message(self, msg: dict[str, Any]) -> None:
        """Handle a single inbox message."""

    def run_forever(self, poll_interval: float = 0.7) -> None:
        logger.info("[%s] Starting agent %s", self.display_name, self.agent_id)
        while True:
            try:
                self.step()
            except Exception as exc:
                logger.warning("[%s] Step error: %s", self.display_name, exc)
            time.sleep(poll_interval)
