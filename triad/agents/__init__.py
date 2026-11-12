from __future__ import annotations

import json
import shlex

from ..config import Settings
from .base import Agent, AgentError
from .claude_agent import ClaudeAgent
from .gemini_agent import GeminiAgent
from .mock import MockAgent
from .mock_pipeline import MockPipelineAgent
from .openai_agent import OpenAIAgent
from .subscription import CLIAgent, ManualAgent

__all__ = ["Agent", "AgentError", "build_agents", "build_pipeline_agents"]

META = {
    "chatgpt": ("ChatGPT", "OpenAI", "chatgpt.com"),
    "gemini": ("Gemini", "Google", "gemini.google.com"),
    "claude": ("Claude", "Anthropic", "claude.ai"),
}


def build_agents(
    settings: Settings,
    force_mock: bool = False,
    modes: dict | None = None,
    allow_manual: bool = False,
) -> dict[str, Agent]:
    """Build the three panelists.

    mode per agent: api (needs key) | cli (subscription via official CLI) | manual (copy/paste, CLI only)
    | mock | auto (api if a key exists, else mock). `modes` overrides the env settings.
    """
    keys = {"chatgpt": settings.openai_api_key, "gemini": settings.gemini_api_key, "claude": settings.anthropic_api_key}
    chosen = {**settings.modes, **{k: v.lower() for k, v in (modes or {}).items() if v}}
    agents: dict[str, Agent] = {}
    for key in ("chatgpt", "gemini", "claude"):
        display, vendor, site = META[key]
        mode = "mock" if force_mock else chosen.get(key, "auto")
        if mode == "auto":
            mode = "api" if keys[key] else "mock"
        if mode == "api" and not keys[key]:
            raise AgentError(f"{display}: mode 'api' needs an API key")
        if mode == "api":
            agents[key] = {
                "chatgpt": lambda: OpenAIAgent(keys["chatgpt"], settings.openai_model, settings.max_tokens, settings.timeout_s),
                "gemini": lambda: GeminiAgent(keys["gemini"], settings.gemini_model, settings.max_tokens, settings.timeout_s),
                "claude": lambda: ClaudeAgent(keys["claude"], settings.anthropic_model, settings.max_tokens,
                                              settings.anthropic_effort, settings.anthropic_fallbacks),
            }[key]()
        elif mode == "cli":
            agents[key] = CLIAgent(
                key, display, vendor, shlex.split(settings.cli_cmds[key]),
                system_flag="--system-prompt" if key == "claude" else None,
                prompt_arg=(key == "gemini"),
                stream_args=["--input-format", "stream-json", "--output-format", "stream-json"] if key == "gemini" else None,
                label=f"{settings.cli_cmds[key].split()[0]} (subscription)",
            )
        elif mode == "manual":
            if not allow_manual:
                raise AgentError(f"{display}: manual mode only works from the terminal (python -m triad)")
            agents[key] = ManualAgent(key, display, vendor, site)
        elif mode == "mock":
            agents[key] = MockAgent(key, display, vendor)
        else:
            raise AgentError(f"{display}: unknown mode '{mode}' (use api, cli, manual, mock, auto)")
    return agents


# role -> (which subscription/vendor plays it, label shown in the UI)
PIPELINE_ROLES = {
    "orchestrator": ("claude", "Orchestrator"),
    "researcher": ("gemini", "Researcher"),
    "innovator": ("claude", "Innovator"),
    "validator": ("chatgpt", "Validator"),
}
WEB_SETTINGS = json.dumps({"permissions": {"allow": ["search_web", "read_url_content"]}})


def build_pipeline_agents(
    settings: Settings,
    force_mock: bool = False,
    modes: dict | None = None,
    allow_manual: bool = False,
) -> dict[str, Agent]:
    """Build the four role agents. Modes are still chosen per vendor (chatgpt / gemini / claude);
    the orchestrator and the innovator are separate Claude calls on different models."""
    keys = {"chatgpt": settings.openai_api_key, "gemini": settings.gemini_api_key, "claude": settings.anthropic_api_key}
    chosen = {**settings.modes, **{k: v.lower() for k, v in (modes or {}).items() if v}}
    agents: dict[str, Agent] = {}
    for role, (vkey, title) in PIPELINE_ROLES.items():
        vdisplay, vendor, site = META[vkey]
        display = f"{title} ({vdisplay})"
        mode = "mock" if force_mock else chosen.get(vkey, "auto")
        if mode == "auto":
            mode = "api" if keys[vkey] else "mock"
        claude_model = settings.orchestrator_model if role == "orchestrator" else settings.innovator_model
        if mode == "api":
            if not keys[vkey]:
                raise AgentError(f"{display}: mode 'api' needs an API key")
            if vkey == "claude":
                a: Agent = ClaudeAgent(keys[vkey], claude_model, settings.max_tokens, settings.anthropic_effort,
                                       settings.anthropic_fallbacks)
            elif vkey == "gemini":
                a = GeminiAgent(keys[vkey], settings.gemini_model, settings.max_tokens, settings.timeout_s)
            else:
                a = OpenAIAgent(keys[vkey], settings.openai_model, settings.max_tokens, settings.timeout_s)
            a.key, a.display = role, display
        elif mode == "cli":
            argv = shlex.split(settings.cli_cmds[vkey])
            stream = None
            label = f"{argv[0]} (subscription)"
            web = False
            if vkey == "claude":
                argv += ["--model", claude_model]
                label = f"{claude_model} via claude (subscription)"
            elif vkey == "gemini":
                stream = ["--input-format", "stream-json", "--output-format", "stream-json"]
                if settings.research_web:
                    # allow-rules must come before -p; everything else stays denied in headless mode
                    argv = [argv[0], "--settings", WEB_SETTINGS, *argv[1:]]
                    stream = ["--settings", WEB_SETTINGS, *stream]
                    web = True
                    label = f"{argv[0]} + web search (subscription)"
            a = CLIAgent(role, display, vendor, argv, system_flag="--system-prompt" if vkey == "claude" else None,
                         prompt_arg=(vkey == "gemini"), stream_args=stream, label=label, web=web)
        elif mode == "manual":
            if not allow_manual:
                raise AgentError(f"{display}: manual mode only works from the terminal (python -m triad)")
            a = ManualAgent(role, display, vendor, site)
        elif mode == "mock":
            a = MockPipelineAgent(role, display, vendor)
        else:
            raise AgentError(f"{display}: unknown mode '{mode}' (use api, cli, manual, mock, auto)")
        agents[role] = a
    return agents
