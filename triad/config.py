from __future__ import annotations

import os
from dataclasses import dataclass

from dotenv import load_dotenv

load_dotenv()


def _env(name: str, default: str | None = None) -> str | None:
    v = os.getenv(name, default)
    return v.strip() if isinstance(v, str) and v.strip() else default


@dataclass(frozen=True)
class Settings:
    openai_api_key: str | None
    openai_model: str
    gemini_api_key: str | None
    gemini_model: str
    anthropic_api_key: str | None
    anthropic_model: str
    anthropic_effort: str
    anthropic_fallbacks: bool
    max_tokens: int
    timeout_s: float
    db_path: str
    # per-agent mode: auto | api | cli | manual | mock   (auto = api if a key exists, else mock)
    modes: dict
    cli_cmds: dict
    orchestrator_model: str = "claude-opus-5-5"
    innovator_model: str = "claude-sonnet-5-5"
    research_web: bool = True
    uploads_dir: str = "uploads"
    research_shards: int = 3
    evidence_weight: float = 0.5


DEFAULT_CLI = {
    # Claude Code (signed in with your Claude plan). No tools, no session files.
    "claude": 'claude -p --output-format text --tools "" --no-session-persistence --disable-slash-commands',
    # Antigravity CLI `agy` (Gemini CLI was shut down for consumer accounts on 2026-06-18).
    # Sign in once by running `agy`. The prompt is appended as the last argument.
    "gemini": "agy -p",
    # OpenAI Codex CLI (npm i -g @openai/codex, sign in with ChatGPT). "-" = read prompt from stdin.
    "chatgpt": "codex exec --skip-git-repo-check --ephemeral -s read-only -",
}


def load_settings() -> Settings:
    return Settings(
        openai_api_key=_env("OPENAI_API_KEY"),
        openai_model=_env("OPENAI_MODEL", "gpt-5"),
        gemini_api_key=_env("GEMINI_API_KEY") or _env("GOOGLE_API_KEY"),
        gemini_model=_env("GEMINI_MODEL", "gemini-3.1-pro-preview"),
        anthropic_api_key=_env("ANTHROPIC_API_KEY"),
        anthropic_model=_env("ANTHROPIC_MODEL", "claude-opus-5-5"),
        anthropic_effort=_env("ANTHROPIC_EFFORT", "high"),
        anthropic_fallbacks=_env("ANTHROPIC_FALLBACKS", "1") != "0",
        max_tokens=int(_env("TRIAD_MAX_TOKENS", "16000")),
        timeout_s=float(_env("TRIAD_TIMEOUT_S", "300")),
        db_path=_env("TRIAD_DB", "triad.db"),
        modes={k: (_env(f"TRIAD_{k.upper()}_MODE", "auto") or "auto").lower() for k in ("chatgpt", "gemini", "claude")},
        cli_cmds={k: _env(f"TRIAD_{k.upper()}_CMD", v) for k, v in DEFAULT_CLI.items()},
        orchestrator_model=_env("TRIAD_ORCHESTRATOR_MODEL", "claude-opus-5-5"),
        innovator_model=_env("TRIAD_INNOVATOR_MODEL", "claude-sonnet-5-5"),
        research_web=_env("TRIAD_RESEARCH_WEB", "1") != "0",
        uploads_dir=_env("TRIAD_UPLOADS", "uploads"),
        research_shards=min(5, max(1, int(_env("TRIAD_RESEARCH_SHARDS", "3")))),
        evidence_weight=min(1.0, max(0.0, float(_env("TRIAD_EVIDENCE_WEIGHT", "0.5")))),
    )
