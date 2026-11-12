from __future__ import annotations

from .base import Agent, AgentError

FALLBACK_BETA = "server-side-fallback-2026-07-01"


class ClaudeAgent(Agent):
    """Claude via the official Anthropic SDK (streaming, adaptive thinking)."""

    key = "claude"
    display = "Claude"
    vendor = "Anthropic"

    def __init__(
        self,
        api_key: str,
        model: str,
        max_tokens: int,
        effort: str = "high",
        use_fallbacks: bool = True,
    ):
        self.api_key, self.model = api_key, model
        self.max_tokens, self.effort = max_tokens, effort
        self.use_fallbacks = use_fallbacks
        self._client = None

    def _get_client(self):
        if self._client is None:
            import anthropic

            self._client = anthropic.AsyncAnthropic(api_key=self.api_key)
        return self._client

    async def _complete(self, system: str, user: str) -> str:
        import anthropic

        client = self._get_client()
        kwargs = dict(
            model=self.model,
            max_tokens=self.max_tokens,
            system=system,
            messages=[{"role": "user", "content": user}],
            thinking={"type": "adaptive"},
            output_config={"effort": self.effort},
        )

        async def run(with_fallbacks: bool):
            if with_fallbacks:
                # Server-side refusal fallback: on a policy decline the API re-runs the
                # request on a fallback model inside the same call.
                async with client.beta.messages.stream(
                    **kwargs, betas=[FALLBACK_BETA], extra_body={"fallbacks": "default"}
                ) as stream:
                    return await stream.get_final_message()
            async with client.messages.stream(**kwargs) as stream:
                return await stream.get_final_message()

        try:
            try:
                msg = await run(self.use_fallbacks)
            except anthropic.BadRequestError as e:
                if self.use_fallbacks and "fallback" in str(e).lower():
                    self.use_fallbacks = False  # platform/model doesn't accept it; stop trying
                    msg = await run(False)
                else:
                    raise
        except anthropic.APIError as e:
            raise AgentError(f"{self.display}: {type(e).__name__}: {e}") from e

        if msg.stop_reason == "refusal":
            raise AgentError(f"{self.display}: request was refused by safety classifiers")
        out = "".join(b.text for b in msg.content if b.type == "text").strip()
        if not out:
            raise AgentError(f"{self.display}: empty reply (stop_reason={msg.stop_reason})")
        return out
