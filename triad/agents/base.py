from __future__ import annotations

import asyncio
from abc import ABC, abstractmethod

import httpx

from ..utils import extract_json


class AgentError(Exception):
    """An agent failed to produce a usable reply."""


class Agent(ABC):
    key: str = ""
    display: str = ""
    vendor: str = ""
    model: str = ""
    is_mock: bool = False

    @abstractmethod
    async def _complete(self, system: str, user: str) -> str:
        """Return the raw text reply of the underlying model."""

    async def ask(self, system: str, user: str) -> dict:
        """Ask for a JSON reply; retry once if the model returned malformed JSON."""
        raw = await self._complete(system, user)
        try:
            return extract_json(raw)
        except ValueError:
            retry_user = (
                user
                + "\n\nYour previous reply was not a valid JSON object. "
                "Reply again with ONLY the JSON object, no prose, no code fences."
            )
            raw = await self._complete(system, retry_user)
            try:
                return extract_json(raw)
            except ValueError as e:
                raise AgentError(f"{self.display}: unparseable reply ({e})") from e

    def describe(self) -> dict:
        return {
            "key": self.key,
            "display": self.display,
            "vendor": self.vendor,
            "model": self.model,
            "mock": self.is_mock,
        }


async def post_json(
    url: str, headers: dict, body: dict, *, timeout: float, retries: int = 3
) -> dict:
    """POST JSON with exponential backoff on 429/5xx/network errors."""
    last: Exception | None = None
    async with httpx.AsyncClient(timeout=timeout) as client:
        for attempt in range(retries + 1):
            try:
                r = await client.post(url, headers=headers, json=body)
            except httpx.TransportError as e:
                last = e
            else:
                if r.status_code == 200:
                    return r.json()
                if r.status_code == 429 and any(
                    s in r.text for s in ("insufficient_quota", "credit_balance", "no credits", "billing")
                ):
                    # Out of credits/quota: retrying cannot help.
                    raise AgentError(f"HTTP 429 (billing/quota): {r.text[:300]}")
                if r.status_code in (429, 500, 502, 503, 504):
                    last = AgentError(f"HTTP {r.status_code}: {r.text[:300]}")
                else:
                    raise AgentError(f"HTTP {r.status_code}: {r.text[:500]}")
            if attempt < retries:
                await asyncio.sleep(2**attempt)
    raise AgentError(f"request failed after {retries + 1} attempts: {last}")
