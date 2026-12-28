"""Optional Groq LLM adapter with strict rate-limiting, timeouts, and deterministic fallback.

Default free-tier model: `openai/gpt-oss-20b` (configurable via GROQ_MODEL env var).
Meta Llama models were moved off Groq's free tier; override GROQ_MODEL if your account
has different model access. The simulation runs 100% locally without GROQ_API_KEY.
"""

from __future__ import annotations

import logging
import os
import time
from collections import deque
from typing import Any

import httpx

logger = logging.getLogger(__name__)

GROQ_ENDPOINT = "https://api.groq.com/openai/v1/chat/completions"
DEFAULT_GROQ_MODEL = "openai/gpt-oss-20b"
MAX_CALLS_PER_MINUTE = 12


class GroqDialogueClient:
    def __init__(
        self,
        *,
        api_key: str | None = None,
        model: str | None = None,
        timeout: float = 5.0,
        max_calls_per_minute: int = MAX_CALLS_PER_MINUTE,
    ) -> None:
        self.api_key = (api_key if api_key is not None else os.environ.get("GROQ_API_KEY", "")).strip()
        self.model = (model if model is not None else os.environ.get("GROQ_MODEL", DEFAULT_GROQ_MODEL)).strip()
        self.timeout = timeout
        self.max_calls_per_minute = max_calls_per_minute
        self._call_times: deque[float] = deque()
        self.last_error: str | None = None

    def is_configured(self) -> bool:
        return bool(self.api_key)

    def status_dict(self, llm_enabled: bool) -> dict[str, Any]:
        return {
            "enabled": llm_enabled,
            "configured": self.is_configured(),
            "model": self.model,
            "active": bool(llm_enabled and self.is_configured()),
            "last_error": self.last_error,
        }

    def _within_rate_limit(self) -> bool:
        now = time.monotonic()
        while self._call_times and now - self._call_times[0] > 60.0:
            self._call_times.popleft()
        return len(self._call_times) < self.max_calls_per_minute

    def generate_line(
        self,
        *,
        resident_name: str,
        personality: str,
        goal: str,
        context: str,
        fallback: str,
        llm_enabled: bool,
    ) -> tuple[str, bool]:
        """Return (text, was_llm_generated). Always falls back cleanly on error/limit."""
        if not llm_enabled or not self.is_configured():
            return fallback, False
        if not self._within_rate_limit():
            self.last_error = "Local rate limit reached; using deterministic fallback."
            return fallback, False

        self._call_times.append(time.monotonic())
        payload: dict[str, Any] = {
            "model": self.model,
            "temperature": 0.7,
            "max_tokens": 220,
            "messages": [
                {
                    "role": "system",
                    "content": (
                        f"You are {resident_name}, a neighbor on Oak Street. "
                        f"Personality: {personality}. Goal: {goal}. "
                        "Reply with ONE short, natural, friendly or in-character neighborhood chat sentence "
                        "(max 24 words). Output only the sentence, no quotes, no explanation. "
                        "Do not invent verified facts."
                    ),
                },
                {"role": "user", "content": context},
            ],
        }
        if self.model.startswith("openai/gpt-oss"):
            payload["reasoning_effort"] = "low"
        try:
            resp = httpx.post(
                GROQ_ENDPOINT,
                headers={"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"},
                json=payload,
                timeout=self.timeout,
            )
            if resp.status_code == 429:
                self.last_error = "Groq rate limit (429); fell back to deterministic dialogue."
                return fallback, False
            if resp.status_code >= 400:
                self.last_error = f"Groq HTTP {resp.status_code}; fell back to deterministic dialogue."
                return fallback, False
            data = resp.json()
            text = (
                data.get("choices", [{}])[0]
                .get("message", {})
                .get("content", "")
                .strip()
                .strip('"')
            )
            if not text:
                return fallback, False
            self.last_error = None
            return text[:220], True
        except Exception as exc:
            self.last_error = f"Groq unavailable ({type(exc).__name__}); using local fallback."
            logger.debug("Groq fallback triggered: %s", exc)
            return fallback, False
