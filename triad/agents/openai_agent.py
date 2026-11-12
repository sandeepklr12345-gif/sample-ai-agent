from __future__ import annotations

from .base import Agent, AgentError, post_json


class OpenAIAgent(Agent):
    """ChatGPT via the OpenAI Responses API."""

    key = "chatgpt"
    display = "ChatGPT"
    vendor = "OpenAI"

    def __init__(self, api_key: str, model: str, max_tokens: int, timeout: float):
        self.api_key, self.model = api_key, model
        self.max_tokens, self.timeout = max_tokens, timeout

    async def _complete(self, system: str, user: str) -> str:
        data = await post_json(
            "https://api.openai.com/v1/responses",
            {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"},
            {
                "model": self.model,
                "instructions": system,
                # json_object mode requires the word "json" in the input text itself.
                "input": "Respond with a single JSON object.\n\n" + user,
                "max_output_tokens": self.max_tokens,
                "text": {"format": {"type": "json_object"}},
            },
            timeout=self.timeout,
        )
        parts: list[str] = []
        for item in data.get("output", []):
            if item.get("type") == "message":
                for c in item.get("content", []):
                    if c.get("type") == "output_text":
                        parts.append(c.get("text", ""))
        out = "".join(parts).strip()
        if not out:
            raise AgentError(f"{self.display}: empty reply (status={data.get('status')})")
        return out
