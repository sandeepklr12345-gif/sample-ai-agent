# TRIAD AI — Three Intelligence, One Decision

Two ways to use ChatGPT, Gemini and Claude together:

* **`pipeline` (default)** - each model has a job: Claude Opus orchestrates and grades, Gemini researches the
  real world (web search, sources), Claude Sonnet invents ideas from that research, ChatGPT checks whether each idea
  would really work and plans it if so. Built for the AI-SCADA project (`triad/profiles/ai_scada.md`).
* **`panel`** - the original three-way debate: independent proposals, cross-examination, scoring, ratification.

<img src="https://raw.githubusercontent.com/sandeepklr12345-gif/sandeepklr12345-gif/58e17ee3f0b63732ab9feb02069dbad16c84ff58/metro/routes/network.svg" width="100%" alt="" />

## Quick start

```bash
pip install -r requirements.txt
cp .env.example .env          # API keys and/or modes (see "Running without API credits")

python -m triad "Design a fault detection layer for a 600 MW unit" --out report.json   # role pipeline
python -m triad "..." --mock                         # offline demo of the pipeline
python -m triad "..." --mode panel --approve-final   # the three-way debate with human approval
uvicorn triad.server:app --port 8000                 # web UI at http://localhost:8000
pytest                                               # no API keys needed
```

## Web workspace and attachments

`python -m uvicorn triad.server:app --port 8000`, then open http://localhost:8000.

* **Home** - describe the problem, attach files (button or drag and drop), start. **Research** is the live room: the
  orchestrator (master, crown) sends tasks to Gemini, Claude Sonnet and ChatGPT, each shown in its own brand style;
  you see who is working, every answer, every score and root cause, and the final report (copy / .md / .json).
  **Reports** replays any past run. **Debates** runs the original three-way panel. **Settings** holds pass score,
  attempts, cycles, offline demo mode and theme.
* **Attachments** - PDF, Word (.docx), PowerPoint (.pptx), text/markdown/CSV/JSON/code, and images (png, jpg, gif,
  webp); up to 8 files, 15 MB each. Text is extracted when you attach; the researcher gets the full text, and the
  orchestrator's brief carries the key facts to every role. Findings from a document cite `attachment:<file>`.
  Pictures are read by Claude Code (Read tool limited to that one picture's folder) and described in text. Scanned
  PDFs have no text: attach their pages as images. Old .doc / .ppt / .xls files must be re-saved in the new formats.
  Files are stored in `uploads/` (git-ignored). Document text is treated as untrusted data, never as instructions.
* Terminal: `python -m triad "..." --attach spec.pdf slides.pptx diagram.png`. Files can only be added before a run
  starts, not into one that is already running.

## The role pipeline (`triad/pipeline.py`)

```
0 Orchestrator (Claude Opus)  brief: sub-questions, constraints, success criteria
1 Researcher   (Gemini+web)   sourced findings, prior art, real constraints          -> gate
2 Innovator    (Claude Sonnet) 2-3 ideas, each citing finding ids                      -> gate
3 Validator    (ChatGPT)      FEASIBLE / FEASIBLE_WITH_CHANGES / NOT_FEASIBLE + plan  -> gate
4 Loop: rejected ideas + objections go back to the innovator (max 3 cycles)
5 Orchestrator: final report, confidence, risks; lessons saved to memory
```

* **Gates** - the orchestrator scores each output against a weighted rubric (`triad/gates.py`), minus a penalty for
  mechanical problems (too few sources, dead links, ideas citing findings that don't exist, a NOT_FEASIBLE verdict
  with no named failing assumption). A weak output gets its **root causes** named and is redone from its previous
  version with a fix instruction.
* **Evidence ledger** (`triad/verify.py`) - the researcher must give a verbatim `quote` (4-40 words) for every finding and
  tag it with the brief question it answers (Q1, Q2 ...). No model judges the quote: the system fetches the cited
  page (public hosts only, redirects re-checked, PDFs read) or opens the attached document and checks the quote on
  it. Each finding becomes `verified`, `partial`, `not_found` (fabricated: dropped before the innovator sees it),
  `unreachable` (bot wall / unreadable: neither rewarded nor blamed) or `no_quote`. The research score is
  `(1-w) x LLM grade + w x evidence score` (w = `TRIAD_EVIDENCE_WEIGHT`, default 0.5; the evidence score is 60 % share of
  checked quotes found + 40 % brief-question coverage). A retry is a **repair**: verified findings are kept as-is, only the
  failed ones are fixed, and uncovered questions get new findings.
* **Parallel research** - with 4+ brief questions the first research attempt is split over up to
  `TRIAD_RESEARCH_SHARDS` (default 3) concurrent researcher calls and merged; a failed shard is retried once.
* **Stopping** - pass score 80 (`--threshold`); within 5 points counts as close enough; stop when a retry improves
  < 3 points or attempts run out (`--max-attempts 3`). The **best** attempt is always the one returned.
* **No repeated mistakes** - root causes and failed assumptions are saved in the `lessons` table and shown to the
  roles in later runs.
* **No approval prompts** - every step streams live in the terminal and web UI.
* Verdicts: `RECOMMENDED`, `RECOMMENDED_WITH_CONDITIONS`, `REJECTED` (with the failing assumptions as evidence).
* Edit the *assumed project constraints* in `triad/profiles/ai_scada.md` (team size, time, data access) - the ideas
  are judged against them.

Existing ChatGPT / Gemini / Claude *subscriptions* do not include API access — you need API keys from
OpenAI, Google AI Studio and the Anthropic Console.

## Running without API credits (subscriptions)

Chat subscriptions don't include API access, so each agent can run in a different **mode**
(`TRIAD_<NAME>_MODE` in `.env`, or `--modes claude=cli,chatgpt=manual,gemini=manual`):

| Mode | How | Cost |
|---|---|---|
| `cli` | Runs the official CLI in the background using its own sign-in: `claude` (Claude Code, your Claude plan), `agy` (Antigravity CLI, Google login), `codex` (Codex CLI, ChatGPT login). | Your subscription / free-tier limits |
| `manual` | Prints each prompt (copied to the clipboard on Windows); you paste it into the website and paste the reply back, ending with a line `END`. Terminal only. | Your subscription |
| `api` | Direct API. | API credits |
| `mock` | Offline demo agents. | Free |

The old Gemini CLI no longer works for consumer accounts (shut down 2026-06-18); use Antigravity (`agy`, installer at
antigravity.google/cli) and `npm i -g @openai/codex`, run each once to sign in, then set that agent to `cli`.
Override the commands with `TRIAD_GEMINI_CMD` / `TRIAD_CHATGPT_CMD` / `TRIAD_CLAUDE_CMD` if needed. Pipeline-only
settings: `TRIAD_ORCHESTRATOR_MODEL` (claude-opus-5-5), `TRIAD_INNOVATOR_MODEL` (claude-sonnet-5-5),
`TRIAD_RESEARCH_WEB=0` to switch off Gemini's web search. Tip (panel): `--rounds 1` keeps manual runs short.
Don't automate the chat websites with scripts or browser bots — that is what the CLI route avoids.

## The protocol (`triad/orchestrator.py`)

| Stage | What happens |
|---|---|
| 0 Roles | A coordinator assigns each agent a secondary lens for *this* problem (falls back to defaults). |
| 1 Propose | All three solve it **blind**, in parallel. |
| 2 Cross-exam | Each critiques the other two. Proposals are anonymised as A/B/C so ideas are judged, not brands. |
| 3 Debate | Up to `--rounds` rounds: concede / defend / update position. Stops early when nobody has open disagreements and everyone prefers the same outcome. |
| 4 Score | Every agent scores every proposal on 6 criteria. Ranking = **peer** mean (self-scores discounted) − 0.25 × high-severity flaws raised in cross-exam. |
| 5 Decide | One agent drafts the final answer. **Every agent ratifies the draft** (endorse / endorse with reservations / reject). Blocking objections trigger a bounded revision. Status: `consensus`, `consensus_with_reservations`, or `contested`. |
| Human | Optional checkpoints between rounds (add guidance or stop) and final approve / revise / reject. |

Design choices that follow your "consensus ≠ voting" principle: agreement is judged on a *draft*, not a
label; rejections are surfaced as `contested` rather than forced; reservations and remaining
disagreements are returned in the result. A failing agent is dropped (the run continues with ≥ 2).

Agents are asked for concise assumptions and evidence, not private chain-of-thought.

## Layout

```
triad/agents/   openai_agent.py (Responses API) · gemini_agent.py (generateContent) ·
                claude_agent.py (official anthropic SDK) · mock.py (offline)
triad/orchestrator.py  pipeline        triad/consensus.py  scoring + agreement detection
triad/prompts.py       all prompts     triad/memory.py     shared memory (SQLite)
triad/server.py        FastAPI + WebSocket     triad/cli.py   terminal UI      web/index.html  web UI
```

## Configuration notes

- Models are env-configurable (`OPENAI_MODEL`, `GEMINI_MODEL`, `ANTHROPIC_MODEL`). Defaults for OpenAI and
  Gemini are my best guesses — **check them against your account's available models.**
- Claude uses `claude-opus-5-5`, adaptive thinking, `ANTHROPIC_EFFORT=high`, and server-side refusal
  fallback (auto-disabled if the API rejects it; set `ANTHROPIC_FALLBACKS=0` to turn off).
- Swapping SQLite for PostgreSQL only means re-implementing the 6 methods in `triad/memory.py`.

## Not yet done / next steps

- Real-API calls are **untested** (no keys in the build environment); only the mock path is verified.
- Web UI is dependency-free HTML/JS; port to React when you want richer interaction.
- Ideas: tool use / web search per agent, cost + token tracking, resumable sessions, per-stage model overrides.
