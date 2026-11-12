"""The TRIAD orchestrator: runs the 5-stage collaboration protocol.

  0 roles       dynamic role assignment (falls back to defaults)
  1 propose     independent, blind proposals (parallel)
  2 cross_exam  each agent critiques the other two (anonymised as A/B/C)
  3 debate      up to `max_rounds` rounds of concede / defend / update; stops early on convergence
  4 score       peer scoring -> evidence-weighted ranking (consensus engine)
  5 synthesize  one agent drafts the final decision; EVERY agent ratifies the draft,
                blocking objections trigger a bounded revision; optional human approval.

Everything is appended to shared memory and streamed through `emit`.
"""
from __future__ import annotations

import asyncio
import inspect
import time
from typing import Awaitable, Callable

from . import consensus, prompts
from .agents.base import Agent
from .memory import Memory
from .utils import lst, text, clamp

LETTERS = "ABCDEFGH"

DEFAULT_ROLES = {
    "chatgpt": ("Architect & synthesizer", "architecture, problem decomposition and merging the final answer"),
    "gemini": ("Explorer", "alternative approaches, research and technical exploration"),
    "claude": ("Critical reviewer", "edge cases, code quality, weaknesses and failure modes"),
}

STAGE_TITLES = {
    "setup": "Setup",
    "roles": "Role assignment",
    "propose": "1 · Independent proposals",
    "cross_exam": "2 · Cross-examination",
    "debate": "3 · Debate",
    "score": "4 · Consensus engine",
    "synthesize": "5 · Final decision",
    "ratify": "5b · Ratification",
    "gate": "Human approval",
    "result": "Result",
}

EmitFn = Callable[[dict], "Awaitable[None] | None"]
GateFn = Callable[[str, dict], Awaitable[dict]]


class TriadError(Exception):
    pass


# --- normalisers -----------------------------------------------------------
def normalize_position(d: dict) -> dict:
    return {
        "title": text(d.get("title")) or "Untitled",
        "approach": text(d.get("approach")),
        "key_components": lst(d.get("key_components")),
        "assumptions": lst(d.get("assumptions")),
        "evidence": lst(d.get("evidence")),
        "risks": lst(d.get("risks")),
        "confidence": round(clamp(d.get("confidence"), 0, 1, default=0.5), 2),
    }


def _dicts(x, keys: list[str]) -> list[dict]:
    out = []
    for item in x if isinstance(x, list) else ([] if x is None else [x]):
        if isinstance(item, dict):
            out.append({k: text(item.get(k)) for k in keys})
        elif text(item):
            out.append({keys[0]: text(item), **{k: "" for k in keys[1:]}})
    return out


def normalize_draft(d: dict) -> dict:
    rs = d.get("recommended_solution")
    if not isinstance(rs, dict):
        rs = {"summary": text(rs)}
    return {
        "recommended_solution": {
            "title": text(rs.get("title")) or "Recommended solution",
            "summary": text(rs.get("summary")),
            "design": lst(rs.get("design")),
            "steps": lst(rs.get("steps")),
        },
        "why_selected": text(d.get("why_selected")),
        "agreed_points": lst(d.get("agreed_points")),
        "remaining_disagreements": _dicts(d.get("remaining_disagreements"), ["topic", "positions"]),
        "risks": _dicts(d.get("risks"), ["risk", "mitigation"]),
        "alternatives": _dicts(d.get("alternatives"), ["title", "when_to_prefer"]),
        "next_steps": lst(d.get("next_steps")),
    }


class Orchestrator:
    def __init__(
        self,
        agents: dict[str, Agent],
        memory: Memory | None = None,
        *,
        emit: EmitFn | None = None,
        gate: GateFn | None = None,
        max_rounds: int = 2,
        max_revisions: int = 1,
        gate_rounds: bool = False,
        gate_final: bool = False,
        timeout: float = 600.0,
    ):
        self.agents = agents
        self.memory = memory or Memory()
        self.emit = emit
        self.gate = gate
        self.max_rounds = max(0, max_rounds)
        self.max_revisions = max(0, max_revisions)
        self.gate_rounds = gate_rounds and gate is not None
        self.gate_final = gate_final and gate is not None
        self.timeout = timeout

    # --- plumbing ----------------------------------------------------------
    async def _log(self, stage: str, kind: str, agent: str | None = None, data=None, rnd: int = 0) -> dict:
        ev = {"ts": time.time(), "stage": stage, "round": rnd, "agent": agent, "kind": kind, "data": data}
        ev["seq"] = self.memory.add_message(self.sid, ev)
        if self.emit:
            r = self.emit(ev)
            if inspect.isawaitable(r):
                await r
        return ev

    async def _stage(self, stage: str, rnd: int = 0, **extra) -> None:
        title = STAGE_TITLES.get(stage, stage) + (f" - round {rnd}" if stage == "debate" else "")
        await self._log(stage, "stage_start", None, {"title": title, **extra}, rnd)

    def _system(self, k: str) -> str:
        role, focus = self.roles[k]
        return prompts.system_prompt(self.agents[k].display, role, focus)

    def _labels(self) -> list[str]:
        return sorted(self.positions)

    async def _fanout(self, stage: str, rnd: int, builder: Callable[[str], str]) -> dict[str, dict]:
        """Ask every active agent in parallel; drop agents that fail; need >= 2 survivors."""

        async def one(k: str):
            try:
                out = await asyncio.wait_for(self.agents[k].ask(self._system(k), builder(k)), self.timeout)
                return k, out, None
            except Exception as e:  # noqa: BLE001 - any failure drops the agent from this run
                return k, None, e

        results = await asyncio.gather(*(one(k) for k in list(self.active)))
        ok: dict[str, dict] = {}
        for k, out, err in results:
            if err is not None:
                msg = f"{type(err).__name__}: {err}" if not isinstance(err, asyncio.TimeoutError) else "timed out"
                await self._log(stage, "agent_error", k, {"error": msg, "dropped": True}, rnd)
                if k in self.active:
                    self.active.remove(k)
            else:
                ok[k] = out
        if len(self.active) < 2:
            raise TriadError(f"fewer than 2 agents left after stage '{stage}'")
        return ok

    async def _gate(self, name: str, payload: dict) -> dict:
        if not self.gate:
            return {"action": "continue"}
        await self._log("gate", "gate_request", None, {"name": name, **payload})
        resp = await self.gate(name, payload) or {}
        note = text(resp.get("note"))
        if note:
            self.human_notes.append(note)
        await self._log("gate", "gate_response", None, {"name": name, **resp})
        return resp

    # --- run ---------------------------------------------------------------
    async def run(self, problem: str) -> dict:
        problem = (problem or "").strip()
        if not problem:
            raise ValueError("problem must not be empty")
        if len(self.agents) < 2:
            raise ValueError("need at least 2 agents")
        self.problem = problem
        self.active = list(self.agents)
        self.labels = {k: LETTERS[i] for i, k in enumerate(self.active)}
        self.key_of = {v: k for k, v in self.labels.items()}
        self.human_notes: list[str] = []
        self.positions: dict[str, dict] = {}
        self._last_open: list[dict] = []
        self.roles = {k: DEFAULT_ROLES.get(k, ("Panelist", "independent expert analysis")) for k in self.active}
        # Prefer a real (non-mock) agent as planner/synthesizer so mocks never write the final answer.
        real = [k for k in self.active if not self.agents[k].is_mock]
        self._synth_pool = real or self.active
        self.synth = "chatgpt" if "chatgpt" in self._synth_pool else self._synth_pool[0]
        self.sid = self.memory.create_session(problem, {"agents": [a.describe() for a in self.agents.values()]})
        await self._log(
            "setup",
            "session_start",
            None,
            {
                "session_id": self.sid,
                "problem": problem,
                "max_rounds": self.max_rounds,
                "agents": [{**self.agents[k].describe(), "label": self.labels[k]} for k in self.active],
            },
        )
        try:
            result = await self._pipeline()
        except TriadError as e:
            await self._log("result", "fatal", None, {"message": str(e)})
            self.memory.finish_session(self.sid, "failed", {"error": str(e)})
            raise
        except asyncio.CancelledError:
            self.memory.finish_session(self.sid, "cancelled", None)
            raise
        self.memory.finish_session(self.sid, result["status"], result)
        await self._log("result", "result", None, result)
        return result

    async def _pipeline(self) -> dict:
        await self._assign_roles()
        initial = await self._propose()
        high_flaws = await self._cross_exam()

        converged, rounds_run, open_items = False, 0, []
        skip_debate = False
        if self.gate_rounds:
            skip_debate = (await self._gate("after_cross_exam", self._gate_summary())).get("action") == "stop"
        if not skip_debate:
            for r in range(1, self.max_rounds + 1):
                converged, open_items = await self._debate_round(r)
                rounds_run = r
                if converged:
                    break
                if self.gate_rounds and r < self.max_rounds:
                    resp = await self._gate(f"after_round_{r}", {**self._gate_summary(), "open": open_items})
                    if resp.get("action") == "stop":
                        break

        ranking = await self._score(high_flaws)

        human_revisions, human_decision = 0, None
        while True:
            draft, status, verdicts = await self._synth_and_ratify(ranking)
            if not self.gate_final:
                break
            resp = await self._gate("final_approval", {"final": draft, "status": status, "ratification": verdicts})
            action = resp.get("action", "approve")
            if action == "revise" and human_revisions < 2:
                human_revisions += 1
                continue
            human_decision = "rejected" if action == "reject" else "approved"
            break
        if human_decision == "rejected":
            status = "rejected_by_human"

        return {
            "session_id": self.sid,
            "problem": self.problem,
            "status": status,
            "debate_converged": converged,
            "rounds_run": rounds_run,
            "human_decision": human_decision,
            "human_notes": self.human_notes,
            "agents": [{**self.agents[k].describe(), "label": self.labels[k]} for k in self.agents],
            "roles": {k: {"role": r, "focus": f} for k, (r, f) in self.roles.items()},
            "initial_proposals": initial,
            "final_positions": self.positions,
            "ranking": ranking,
            "open_disagreements": open_items,
            "ratification": verdicts,
            "final": draft,
        }

    def _gate_summary(self) -> dict:
        return {"positions": {l: {"title": p["title"], "approach": p["approach"], "agent": p["agent"]} for l, p in self.positions.items()}}

    # --- stage 0 -----------------------------------------------------------
    async def _assign_roles(self) -> None:
        await self._stage("roles")
        planner = self.synth
        sys, user = prompts.roles_prompt(self.problem, list(self.active))
        try:
            out = await asyncio.wait_for(self.agents[planner].ask(sys, user), self.timeout)
            for k, v in (out.get("roles") or {}).items():
                if k in self.roles and isinstance(v, dict) and text(v.get("role")):
                    self.roles[k] = (text(v["role"]), text(v.get("focus")) or self.roles[k][1])
            s = text(out.get("synthesizer"))
            if s in self.active and s in self._synth_pool:
                self.synth = s
            await self._log("roles", "roles", planner,
                            {"roles": {k: {"role": r, "focus": f} for k, (r, f) in self.roles.items()},
                             "synthesizer": self.synth, "rationale": text(out.get("rationale"))})
        except Exception as e:  # noqa: BLE001 - defaults are fine
            await self._log("roles", "info", planner, {"message": f"role planner failed ({e}); using defaults"})

    # --- stage 1 -----------------------------------------------------------
    async def _propose(self) -> dict:
        await self._stage("propose")
        labels = sorted(self.labels.values())
        outs = await self._fanout("propose", 0, lambda k: prompts.propose(self.problem, self.labels[k], labels, self.human_notes))
        for k, out in outs.items():
            pos = {**normalize_position(out), "agent": k}
            self.positions[self.labels[k]] = pos
            await self._log("propose", "agent_output", k, {"label": self.labels[k], **pos})
        self.initial_titles = {l: p["title"] for l, p in self.positions.items()}
        return {l: dict(p) for l, p in self.positions.items()}

    # --- stage 2 -----------------------------------------------------------
    async def _cross_exam(self) -> dict[str, int]:
        await self._stage("cross_exam")
        labels = self._labels()
        snapshot = {l: dict(p) for l, p in self.positions.items()}
        outs = await self._fanout(
            "cross_exam", 0,
            lambda k: prompts.cross_exam(self.problem, self.labels[k], labels, snapshot, self.human_notes),
        )
        self.critiques_against: dict[str, list[dict]] = {l: [] for l in labels}
        high = {l: 0 for l in labels}
        for k, out in outs.items():
            me = self.labels[k]
            parsed = []
            for c in out.get("critiques") or []:
                if not isinstance(c, dict):
                    continue
                t = text(c.get("target")).upper()
                if t not in snapshot or t == me:
                    continue
                flaws = [consensus.normalize_flaw(f) for f in (c.get("flaws") or [])]
                entry = {
                    "target": t,
                    "strengths": lst(c.get("strengths")),
                    "flaws": flaws,
                    "missing_assumptions": lst(c.get("missing_assumptions")),
                    "better_ideas": lst(c.get("better_ideas")),
                }
                parsed.append(entry)
                self.critiques_against[t].append({"from": me, **{kk: vv for kk, vv in entry.items() if kk != "target"}})
                high[t] += sum(1 for f in flaws if f["severity"] == "high")
            await self._log("cross_exam", "agent_output", k,
                            {"label": me, "critiques": parsed, "self_revision": text(out.get("self_revision"))})
        return high

    # --- stage 3 -----------------------------------------------------------
    async def _debate_round(self, r: int) -> tuple[bool, list[dict]]:
        await self._stage("debate", r)
        labels = self._labels()
        snapshot = {l: dict(p) for l, p in self.positions.items()}
        prev_open = self._last_open

        def against(k: str) -> list[dict]:
            me = self.labels[k]
            if r == 1:
                return self.critiques_against.get(me, [])
            return [{"from": o["from"], "open_disagreement": o["item"]} for o in prev_open if o["from"] != me]

        outs = await self._fanout(
            "debate", r,
            lambda k: prompts.debate(
                self.problem, self.labels[k], labels, r, snapshot, against(k),
                [f"{o['from']}: {o['item']}" for o in prev_open], self.human_notes,
            ),
        )
        responses: dict[str, dict] = {}
        for k, out in outs.items():
            me = self.labels[k]
            up = out.get("updated_position") if isinstance(out.get("updated_position"), dict) else {}
            if up:
                merged = {**self.positions[me], **{kk: vv for kk, vv in up.items() if vv}}
                self.positions[me] = {**normalize_position(merged), "agent": k}
            resp = {
                "concessions": _dicts(out.get("concessions"), ["point", "accepted_because"]),
                "defenses": _dicts(out.get("defenses"), ["point", "evidence"]),
                "preferred_outcome": out.get("preferred_outcome"),
                "open_disagreements": lst(out.get("open_disagreements")),
            }
            responses[me] = resp
            await self._log("debate", "agent_output", k,
                            {"label": me, **resp, "updated_position": self.positions[me]}, r)
        converged, info = consensus.debate_converged(responses, labels)
        self._last_open = info["open"]
        await self._log("debate", "round_summary", None, {"converged": converged, **info}, r)
        return converged, info["open"]

    # --- stage 4 -----------------------------------------------------------
    async def _score(self, high_flaws: dict[str, int]) -> list[dict]:
        await self._stage("score")
        labels = self._labels()
        snapshot = {l: dict(p) for l, p in self.positions.items()}
        outs = await self._fanout(
            "score", 0, lambda k: prompts.score(self.problem, self.labels[k], labels, snapshot, self.human_notes)
        )
        by_rater = {}
        for k, out in outs.items():
            s = out.get("scores")
            by_rater[self.labels[k]] = {str(t).upper(): v for t, v in s.items()} if isinstance(s, dict) else {}
            await self._log("score", "agent_output", k, {"label": self.labels[k], "scores": by_rater[self.labels[k]]})
        # Labels track each proposal's lineage: show the ORIGINAL title (what was proposed) next to
        # where it ended up after debate, since positions often converge on a hybrid.
        ranking = consensus.aggregate_scores(by_rater, high_flaws, self.initial_titles)
        for row in ranking:
            row["final_title"] = self.positions[row["label"]]["title"]
        await self._log("score", "ranking", None, {"ranking": ranking})
        return ranking

    # --- stage 5 -----------------------------------------------------------
    async def _synthesize(self, ranking, blocking=None, previous=None) -> dict:
        labels = self._labels()
        open_items = [f"{o['from']}: {o['item']}" for o in self._last_open]
        sys, user = prompts.synthesize(
            self.problem, labels, self.positions, ranking, open_items, self.human_notes, blocking, previous
        )
        last: Exception | None = None
        for k in [self.synth] + [a for a in self.active if a != self.synth]:
            if k not in self.active:
                continue
            try:
                out = await asyncio.wait_for(self.agents[k].ask(sys, user), self.timeout)
            except Exception as e:  # noqa: BLE001
                last = e
                await self._log("synthesize", "agent_error", k, {"error": str(e)})
                continue
            draft = normalize_draft(out)
            await self._log("synthesize", "draft", k, {**draft, "revision": previous is not None})
            return draft
        raise TriadError(f"synthesis failed: {last}")

    async def _ratify(self, draft: dict) -> tuple[str, dict]:
        await self._stage("ratify")
        labels = self._labels()
        outs = await self._fanout(
            "ratify", 0, lambda k: prompts.ratify(self.problem, self.labels[k], labels, draft)
        )
        verdicts = {}
        for k, out in outs.items():
            v = consensus.normalize_verdict(out)
            verdicts[self.labels[k]] = {**v, "agent": k}
            await self._log("ratify", "agent_output", k, {"label": self.labels[k], **v})
        status = consensus.ratification_status(verdicts)
        await self._log("ratify", "status", None, {"status": status})
        return status, verdicts

    async def _synth_and_ratify(self, ranking: list[dict]) -> tuple[dict, str, dict]:
        await self._stage("synthesize")
        draft = await self._synthesize(ranking)
        revisions = 0
        while True:
            status, verdicts = await self._ratify(draft)
            if status != "contested" or revisions >= self.max_revisions:
                return draft, status, verdicts
            blocking = [
                f"{l}: {b}"
                for l, v in verdicts.items()
                for b in (v["blocking_issues"] or v["reservations"] or ["rejected without a stated reason"])
                if v["verdict"] == "reject"
            ]
            revisions += 1
            await self._stage("synthesize", revision=revisions)
            draft = await self._synthesize(ranking, blocking=blocking, previous=draft)
