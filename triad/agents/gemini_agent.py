from __future__ import annotations

from .base import Agent, AgentError, post_json


class GeminiAgent(Agent):
    """Gemini via the generateContent REST endpoint."""

    key = "gemini"
    display = "Gemini"
    vendor = "Google"

    def __init__(self, api_key: str, model: str, max_tokens: int, timeout: float):
        self.api_key, self.model = api_key, model
        self.max_tokens, self.timeout = max_tokens, timeout

    async def _complete(self, system: str, user: str) -> str:
        data = await post_json(
            f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent",
            {"x-goog-api-key": self.api_key, "Content-Type": "application/json"},
            {
                "systemInstruction": {"parts": [{"text": system}]},
                "contents": [{"role": "user", "parts": [{"text": user}]}],
                "generationConfig": {
                    "responseMimeType": "application/json",
                    "maxOutputTokens": self.max_tokens,
                },
            },
            timeout=self.timeout,
        )
        cands = data.get("candidates") or []
        if not cands:
            raise AgentError(f"{self.display}: no candidates ({data.get('promptFeedback')})")
        parts = (cands[0].get("content") or {}).get("parts") or []
        out = "".join(p.get("text", "") for p in parts if not p.get("thought")).strip()
        if not out:
            raise AgentError(f"{self.display}: empty reply (finish={cands[0].get('finishReason')})")
        return out
