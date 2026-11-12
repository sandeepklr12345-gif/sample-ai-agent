"""Role pipeline: Orchestrator (gate + brief + final) / Researcher / Innovator / Validator.

  brief -> research --gate A--> [ innovate --gate B--> validate --gate C--> cycle review ]* -> final report

Each gate scores the stage output (weighted rubric - mechanical penalty). On a weak score the orchestrator names the
ROOT CAUSES and a fix instruction, and the same role updates its previous output. The loop stops when the score passes,
is close enough, stops improving, or runs out of attempts - and the BEST attempt is always the one returned.
Mistakes are written to memory and fed to later prompts so they are not repeated.
"""
from __future__ import annotations

import asyncio
import dataclasses
import inspect
import re
import time
from pathlib import Path
from typing import Awaitable, Callable

from . import gates, pipeline_prompts as pp, verify
from .agents.base import Agent
from .gates import VERDICT_RANK, Policy, issue
from .memory import Memory
from .utils import lst, text

PROFILE_DIR = Path(__file__).resolve().parent / "profiles"
ROLES = ("orchestrator", "researcher", "innovator", "validator")
SYSTEMS = {
    "orchestrator": pp.ORCH_SYSTEM,
    "researcher": pp.RESEARCHER_SYSTEM,
    "innovator": pp.INNOVATOR_SYSTEM,
    "validator": pp.VALIDATOR_SYSTEM,
}
STAGE_TITLES = {
    "attachments": "Reading your attachments",
    "brief": "0 · Orchestrator brief",
    "research": "1 · Research & real-world possibilities",
    "innovate": "2 · Innovation",
    "validate": "3 · Real-world validation",
    "final": "4 · Final report",
}


class PipelineError(Exception):
    pass


def load_profile(name: str = "ai_scada") -> str:
    p = PROFILE_DIR / f"{name}.md"
    return p.read_text(encoding="utf-8") if p.exists() else "No project profile provided."


async def _default_url_checker(urls: list[str]) -> dict[str, str]:
    return await gates.check_urls(urls)


class Pipeline:
    def __init__(
        self,
        agents: dict[str, Agent],
        memory: Memory | None = None,
        *,
        emit: Callable[[dict], "Awaitable[None] | None"] | None = None,
        policy: Policy | None = None,
        profile: str | None = None,
        url_checker: Callable[[list[str]], Awaitable[dict]] | None = None,
        timeout: float = 900.0,
        image_reader: Callable[[dict], Awaitable[str]] | None = None,
        page_fetcher: Callable[[str], Awaitable[str | None]] | None = None,
    ):
        missing = [r for r in ROLES if r not in agents]
        if missing:
            raise ValueError(f"missing agents for roles: {missing}")
        self.agents = agents
        self.memory = memory or Memory()
        self.emit = emit
        self.policy = policy or Policy()
        self.profile = profile if profile is not None else load_profile()
        self.url_checker = url_checker or _default_url_checker
        self.timeout = timeout
        self.image_reader = image_reader
        self.pages = verify.PageCache(page_fetcher)
        self.attachments: list[dict] = []
        self._stage, self._cycle = "setup", 0

    # --- plumbing ---------------------------------------------------------------------------------
    async def _log(self, stage: str, kind: str, agent: str | None = None, data=None, cycle: int = 0) -> dict:
        ev = {"ts": time.time(), "stage": stage, "round": cycle, "agent": agent, "kind": kind, "data": data}
        ev["seq"] = self.memory.add_message(self.sid, ev)
        if self.emit:
            r = self.emit(ev)
            if inspect.isawaitable(r):
                await r
        return ev

    async def _call(self, role: str, user: str, activity: str = "") -> dict:
        """One model call. Emits working start/end events so the UI can show who is busy with what."""
        await self._log(self._stage, "working", role, {"state": "start", "activity": activity}, self._cycle)
        try:
            return await asyncio.wait_for(self.agents[role].ask(SYSTEMS[role], user), self.timeout)
        finally:
            await self._log(self._stage, "working", role, {"state": "end", "activity": activity}, self._cycle)

    async def _title(self, stage: str, cycle: int = 0, suffix: str = "") -> None:
        self._stage, self._cycle = stage, cycle
        t = STAGE_TITLES.get(stage, stage) + (f" · cycle {cycle}" if cycle and stage in ("innovate", "validate") else "") + suffix
        await self._log(stage, "stage_start", None, {"title": t}, cycle)

    # --- run ----------------------------------------------------------------------------------------
    async def run(self, problem: str, attachments: list[dict] | None = None) -> dict:
        problem = (problem or "").strip()
        if not problem:
            raise ValueError("problem must not be empty")
        self.problem = problem
        self.attachments = [dict(a) for a in (attachments or [])]
        self.run_lessons: list[tuple[str, str]] = []
        self.lessons = self.memory.get_lessons(10)
        self.sid = self.memory.create_session(problem, {"mode": "pipeline", "agents": [a.describe() for a in self.agents.values()]})
        await self._log("setup", "session_start", None, {
            "session_id": self.sid, "problem": problem, "mode": "pipeline",
            "policy": dataclasses.asdict(self.policy), "lessons": self.lessons,
            "agents": [{**self.agents[r].describe(), "role": r} for r in ROLES],
            "attachments": [{k: a.get(k) for k in ("name", "kind", "size", "chars", "truncated", "note")} for a in self.attachments],
        })
        try:
            await self._read_images()
            result = await self._pipeline()
        except PipelineError as e:
            await self._log("result", "fatal", None, {"message": str(e)})
            self.memory.finish_session(self.sid, "failed", {"error": str(e)})
            raise
        except asyncio.CancelledError:
            self.memory.finish_session(self.sid, "cancelled", None)
            raise
        finally:
            await self.pages.close()
        self.memory.finish_session(self.sid, result["verdict"], result)
        await self._log("result", "result", None, result)
        return result

    async def _read_images(self) -> None:
        pics = [a for a in self.attachments if a.get("kind") == "image" and not a.get("text")]
        if not pics:
            return
        await self._title("attachments")
        for a in pics:
            if not self.image_reader:
                a["note"] = "pictures can only be read when Claude runs through the claude command"
                await self._log("attachments", "info", "innovator", {"message": f"Could not read {a['name']}: {a['note']}"})
                continue
            await self._log("attachments", "working", "innovator", {"state": "start", "activity": f"Reading picture {a['name']}"})
            try:
                a["text"] = (await asyncio.wait_for(self.image_reader(a), 300))[:20_000]
                a["chars"] = len(a["text"])
                await self._log("attachments", "info", "innovator", {"message": f"Read picture {a['name']} ({a['chars']} characters of description)"})
            except Exception as e:  # noqa: BLE001 - a picture we cannot read must not stop the run
                a["note"] = f"could not be read: {e}"
                await self._log("attachments", "info", "innovator", {"message": f"Could not read picture {a['name']}: {e}"})
            finally:
                await self._log("attachments", "working", "innovator", {"state": "end", "activity": ""})

    TASKS = {
        "research": "Research the brief: sourced findings, prior art and its limits, datasets and tools, real-world constraints.",
        "innovate": "Propose 2-3 ideas that build on the findings (cite their ids) and go beyond the prior art.",
        "validate": "Red-team every idea against real-world constraints, give a verdict, and plan the ones that can work.",
    }
    ACTIVITY = {"research": "Searching the web and reading sources", "innovate": "Designing ideas", "validate": "Red-teaming the ideas"}

    def _task_text(self, stage: str, cycle: int, suffix: str) -> str:
        if stage == "research" and "addendum" in suffix:
            return "Answer the validator's open questions with sourced findings."
        if stage == "research" and any(a.get("text") for a in self.attachments):
            return self.TASKS[stage] + f" Read the {sum(1 for a in self.attachments if a.get('text'))} attached document(s) too."
        if stage == "innovate" and cycle > 1:
            return "Earlier ideas were rejected. Propose improved ideas that fix the validator's objections."
        return self.TASKS[stage]

    # --- the stage loop (attempt -> gate -> root cause -> update) ---------------------------------------------
    async def _run_stage(
        self, stage: str, role: str, build_user: Callable[[int, list, dict | None], str],
        normalize: Callable[[dict], dict], mech: Callable[[dict], Awaitable[tuple[list, dict | None]]],
        gate_extra: str = "", cycle: int = 0, title_suffix: str = "",
        caller: Callable[[int, list, dict | None], Awaitable[dict]] | None = None,
        score_adjust: Callable[[dict, float], float] | None = None,
    ) -> dict:
        p = self.policy
        await self._title(stage, cycle, title_suffix)
        history: list[dict] = []
        outs: list[dict | None] = []
        gates_: list[dict] = []
        scores: list[float] = []
        stop = None
        for attempt in range(1, p.max_attempts + 1):
            previous = next((o for o in reversed(outs) if o), None)
            out, err = None, ""
            last = history[-1] if history else None
            await self._log(stage, "dispatch", "orchestrator", {
                "to": role, "stage": stage, "attempt": attempt, "text": self._task_text(stage, cycle, title_suffix),
                "retry": bool(last), "previous_score": last["score"] if last else None,
                "fix_instruction": last["fix_instruction"] if last else "",
                "root_causes": last["root_causes"][:3] if last else [],
            }, cycle)
            try:
                raw = await (caller(attempt, history, previous) if caller
                             else self._call(role, build_user(attempt, history, previous), self.ACTIVITY[stage]))
                out = normalize(raw)
            except Exception as e:  # noqa: BLE001 - a failed call is just a failed attempt
                err = "timed out" if isinstance(e, asyncio.TimeoutError) else f"{type(e).__name__}: {e}"
            mech_issues: list[dict] = []
            urls = None
            if out is None:
                gate = {"criteria": {}, "fix_instruction": "Reply with exactly the required JSON object and nothing else.",
                        "root_causes": [issue("agent_error", stage, err)], "solution_score": 0.0,
                        "improve_next": [], "research_questions": []}
                score = 0.0
            else:
                await self._log(stage, "agent_output", role, {"attempt": attempt, "output": out}, cycle)
                mech_issues, urls = await mech(out)
                hard = [i for i in mech_issues if i["hard"]]
                if hard:
                    gate = {"criteria": {}, "root_causes": mech_issues, "solution_score": 0.0, "improve_next": [],
                            "research_questions": [], "fix_instruction": " ".join(i["explanation"] for i in hard)}
                    score = 0.0
                else:
                    try:
                        graw = await self._call("orchestrator", pp.gate(stage, attempt, self.brief, self.profile, out, mech_issues, gate_extra, urls),
                                                f"Grading the {stage} (attempt {attempt})")
                        gate = gates.parse_gate(stage, graw)
                        base = gates.weighted_score(stage, gate["criteria"])
                        if not gate["criteria"]:
                            raise ValueError("gate returned no criteria")
                        if score_adjust:
                            base = score_adjust(out, base)
                    except Exception as e:  # noqa: BLE001
                        gate = {"criteria": {}, "root_causes": [issue("gate_error", stage, f"{type(e).__name__}: {e}")],
                                "fix_instruction": "", "solution_score": 0.0, "improve_next": [], "research_questions": []}
                        base = 50.0
                    gate["root_causes"] = mech_issues + gate["root_causes"]
                    score = max(0.0, round(base - gates.mech_penalty(mech_issues), 1))
            outs.append(out)
            gates_.append(gate)
            scores.append(score)
            summary = {"attempt": attempt, "score": score, "root_causes": gate["root_causes"],
                       "fix_instruction": gate["fix_instruction"], "criteria": gate["criteria"]}
            history.append(summary)
            stop = gates.decide_stop(scores, p) if out is not None or attempt >= p.max_attempts else None
            await self._log(stage, "attempt", role, {
                "stage": stage, "role": role, "attempt": attempt, "score": score, "threshold": p.threshold,
                "passed": score >= p.threshold, **{k: summary[k] for k in ("criteria", "root_causes", "fix_instruction")},
                "urls": {u: s for u, s in (urls or {}).items() if s != "ok"} or None, "stop": stop,
                "evidence": out.get("ledger") if out else None,
            }, cycle)
            if stop:
                break

        valid = [i for i, o in enumerate(outs) if o is not None]
        if not valid:
            raise PipelineError(f"{stage}: {role} produced no usable output in {len(outs)} attempts ({history[-1]['root_causes'][0]['explanation'][:200]})")
        best = max(valid, key=lambda i: (scores[i], i))
        await self._log(stage, "stop", None, {
            "stage": stage, "reason": stop or "max_attempts", "attempts": len(outs), "best_attempt": best + 1,
            "best_score": scores[best], "returned": "best attempt" if best != len(outs) - 1 else "last attempt",
            "passed": scores[best] >= p.threshold,
        }, cycle)
        if scores[0] < p.threshold:  # remember what went wrong first time
            for rc in history[0]["root_causes"][:2]:
                if rc["type"] not in ("agent_error", "gate_error"):
                    self.run_lessons.append((stage, f"{rc['type']}: {rc['explanation'] or rc['where']}"))
        return {"output": outs[best], "gate": gates_[best], "score": scores[best], "attempts": len(outs),
                "stop": stop or "max_attempts", "passed": scores[best] >= p.threshold}

    # --- the pipeline ------------------------------------------------------------------------------------------
    async def _pipeline(self) -> dict:
        p = self.policy
        await self._title("brief")
        try:
            b = await self._call("orchestrator", pp.brief(self.problem, self.profile, self.lessons, self.attachments),
                                 "Framing the problem")
            self.brief = {k: (text(v) if k == "restated_problem" else lst(v)) for k, v in b.items()}
        except Exception as e:  # noqa: BLE001
            await self._log("brief", "info", "orchestrator", {"message": f"brief failed ({e}); using the raw problem"})
            self.brief = {"restated_problem": self.problem, "sub_questions": [], "constraints": [], "success_criteria": [], "research_focus": []}
        # number the brief questions so every finding can say which one it answers (and coverage can be counted)
        self.brief["sub_questions"] = [f"Q{i}: " + re.sub(r"^\s*Q?\d+\s*[:.)-]\s*", "", q)
                                       for i, q in enumerate(self.brief.get("sub_questions", []), start=1)]
        await self._log("brief", "agent_output", "orchestrator", {"attempt": 1, "output": self.brief})

        # ---- research: quote-checked evidence ledger ----
        def make_research_mech(policy, subs):
            async def research_mech(out):
                urls = [f["source_url"] for f in out["findings"] if f["source_url"].startswith(("http://", "https://"))]
                st = await self.url_checker(urls) if urls else {}
                await verify.verify_findings(out["findings"], self.pages, self.attachments)
                out["ledger"] = verify.summarize(out["findings"], subs)
                return gates.check_research(out, policy, st) + verify.ledger_issues(out["findings"], out["ledger"]), st
            return research_mech

        def evidence_blend(out, base):
            return round((1 - p.evidence_weight) * base + p.evidence_weight * out["ledger"]["score"], 1)

        async def research_caller(attempt, history, previous):
            """Attempt 1 splits the brief questions over parallel researchers; later attempts repair one merged answer."""
            subs = self.brief.get("sub_questions") or []
            n = min(p.research_shards, len(subs) // 2)
            if attempt > 1 or n < 2:
                return await self._call("researcher", pp.research(attempt, self.brief, self.profile, self.lessons, history, previous,
                                                                  attachments=self.attachments), self.ACTIVITY["research"])
            shards = [subs[i::n] for i in range(n)]

            async def one(qs):
                label = "Researching " + ", ".join(q.split(":")[0] for q in qs)
                err: Exception | None = None
                for _ in (1, 2):  # a failed shard gets one more try before it is dropped
                    try:
                        return gates.normalize_research(await self._call(
                            "researcher", pp.research(1, self.brief, self.profile, self.lessons, [], None, attachments=self.attachments, shard=qs), label))
                    except Exception as e:  # noqa: BLE001
                        err = e
                raise err  # type: ignore[misc]

            results = await asyncio.gather(*(one(q) for q in shards), return_exceptions=True)
            good = [r for r in results if isinstance(r, dict)]
            if not good:
                raise next(r for r in results if isinstance(r, Exception))
            if len(good) < len(results):
                await self._log("research", "info", "researcher", {"message": f"{len(results) - len(good)} of {len(results)} research shards failed; continuing with the rest"}, self._cycle)
            merged = good[0]
            for r in good[1:]:
                merged = gates.merge_research(merged, r)
            return merged

        def keep_checked(r: dict) -> dict:
            """Only findings whose quote was not contradicted by the page go forward to the innovator."""
            r["dropped"] = [{"id": f["id"], "claim": f["claim"], "source_url": f["source_url"]} for f in r["findings"] if f["verification"] == "not_found"]
            r["findings"] = [f for f in r["findings"] if f["verification"] != "not_found"]
            return r

        named = [a["name"] for a in self.attachments if a.get("text")]
        att_ctx = (f"\nTHE USER ATTACHED THESE DOCUMENTS FOR THE RESEARCHER: {named}. Findings citing 'attachment:<file name>' as "
                   "their source are legitimate; judge them on whether the document really says it.\n") if named else ""
        res = await self._run_stage(
            "research", "researcher",
            lambda a, h, prev: pp.research(a, self.brief, self.profile, self.lessons, h, prev, attachments=self.attachments),
            gates.normalize_research, make_research_mech(p, self.brief["sub_questions"]), gate_extra=att_ctx,
            caller=research_caller, score_adjust=evidence_blend,
        )
        research, research_score = keep_checked(res["output"]), res["score"]
        if research["dropped"]:
            await self._log("research", "info", "orchestrator", {"message": "Dropped findings whose quote is not on the cited page: " + ", ".join(d["id"] for d in research["dropped"])})
        if not research["findings"]:
            raise PipelineError("research: no finding survived the quote check (no cited page contained its quote)")

        cycles: list[dict] = []
        feedback: list[str] = []
        failed: list[dict] = []
        addenda = 0
        stop_reason = "max_cycles"
        for c in range(1, p.max_cycles + 1):
            ids = {f["id"] for f in research["findings"]}

            async def innov_mech(out, ids=ids):
                return gates.check_ideas(out, ids), None

            inn = await self._run_stage(
                "innovate", "innovator",
                lambda a, h, prev: pp.innovate(a, self.brief, research, self.profile, self.lessons, h, prev, feedback, failed),
                gates.normalize_ideas, innov_mech, gate_extra=f"\nRESEARCH FINDINGS (for traceability):\n{pp.compact(research['findings'])}\n", cycle=c,
            )
            ideas = inn["output"]
            idea_ids = [i["id"] for i in ideas["ideas"]]

            async def val_mech(out, idea_ids=idea_ids):
                return gates.check_validation(out, idea_ids), None

            val = await self._run_stage(
                "validate", "validator",
                lambda a, h, prev: pp.validate(a, self.brief, research, ideas, self.profile, self.lessons, h, prev),
                gates.normalize_validation, val_mech, gate_extra=f"\nIDEAS BEING VALIDATED:\n{pp.compact(ideas)}\n", cycle=c,
            )
            v, g = val["output"], val["gate"]
            verdict = v["overall_verdict"]
            sol = g["solution_score"] if verdict != "NOT_FEASIBLE" else min(g["solution_score"], 40.0)
            satisfied = verdict == "FEASIBLE" and sol >= p.solution_threshold
            near = verdict == "FEASIBLE" and sol >= p.solution_threshold - p.near_margin
            cyc = {"cycle": c, "verdict": verdict, "solution_score": round(sol, 1), "best_idea_id": v["best_idea_id"],
                   "ideas": ideas, "validation": v, "scores": {"innovate": inn["score"], "validate": val["score"]},
                   "satisfied": satisfied, "near": near}
            cycles.append(cyc)
            prior = [x["solution_score"] for x in cycles[:-1]]
            decision = ("satisfied" if satisfied else "near_threshold" if near
                        else "no_progress" if prior and sol - max(prior) < p.min_improve
                        else "max_cycles" if c == p.max_cycles else None)
            await self._log("validate", "cycle_summary", "orchestrator", {
                "cycle": c, "verdict": verdict, "solution_score": cyc["solution_score"], "best_idea_id": v["best_idea_id"],
                "decision": decision or "run another cycle", "improve_next": g["improve_next"],
                "research_questions": g["research_questions"],
            }, c)
            if decision:
                stop_reason = decision
                break

            # ---- learn from this cycle, then try again ----
            best_v = next((x for x in v["validations"] if x["idea_id"] == v["best_idea_id"]), None)
            titles = {i["id"]: i["title"] for i in ideas["ideas"]}
            for x in v["validations"]:
                failed.append({"idea": titles.get(x["idea_id"], x["idea_id"]), "verdict": x["verdict"],
                               "why": [a["assumption"] + (f" - {a['why']}" if a["why"] else "") for a in x["failing_assumptions"]] + x["required_changes"]})
            feedback = list(dict.fromkeys(
                g["improve_next"] + (best_v["required_changes"] if best_v else []) + [a["assumption"] for x in v["validations"] for a in x["failing_assumptions"]]
            ))[:10]
            for a in (best_v["failing_assumptions"] if best_v else [])[:2]:
                self.run_lessons.append(("innovate", f"an idea failed validation because: {a['assumption']}"))
            if g["research_questions"] and addenda < p.max_research_addenda:
                addenda += 1
                nxt = len(research["findings"]) + 1
                small = dataclasses.replace(p, min_findings=2)

                add_mech = make_research_mech(small, [])

                add = await self._run_stage(
                    "research", "researcher",
                    lambda a, h, prev, q=g["research_questions"], n=nxt: pp.research(a, self.brief, self.profile, self.lessons, h, prev, q, n, self.attachments),
                    lambda raw, n=nxt: gates.normalize_research(raw, n), add_mech, gate_extra=att_ctx, cycle=c, title_suffix=" · addendum",
                    score_adjust=evidence_blend,
                )
                prior_dropped = research.get("dropped", [])
                research = gates.merge_research(research, keep_checked(add["output"]))
                research["dropped"] = prior_dropped + add["output"]["dropped"]
                research["ledger"] = verify.summarize(research["findings"], self.brief["sub_questions"])

        # ---- pick the best cycle and build the report ----
        best = max(cycles, key=lambda x: (VERDICT_RANK[x["verdict"]], x["solution_score"]))
        label = ("RECOMMENDED" if best["verdict"] == "FEASIBLE" and (best["satisfied"] or best["near"])
                 else "RECOMMENDED_WITH_CONDITIONS" if best["verdict"] != "NOT_FEASIBLE" else "REJECTED")
        bv = next((x for x in best["validation"]["validations"] if x["idea_id"] == best["best_idea_id"]), None)
        bi = next((x for x in best["ideas"]["ideas"] if x["id"] == best["best_idea_id"]), None)
        confidence = round(0.4 * best["solution_score"] + 0.2 * research_score + 0.2 * best["scores"]["innovate"] + 0.2 * best["scores"]["validate"], 1)
        await self._title("final")
        try:
            narrative = await self._call("orchestrator", pp.final(self.problem, self.brief, self.profile, label, {"idea": bi, "validation": bv}, [
                {k: c[k] for k in ("cycle", "verdict", "solution_score", "scores", "satisfied")} for c in cycles], research),
                "Writing the final report")
        except Exception as e:  # noqa: BLE001
            await self._log("final", "info", "orchestrator", {"message": f"final narrative failed ({e}); report built from the data only"})
            narrative = {}
        raw_n = narrative if isinstance(narrative, dict) else {}
        narrative = {
            "headline": text(raw_n.get("headline")), "recommendation_summary": text(raw_n.get("recommendation_summary")),
            "why": text(raw_n.get("why")), "how_it_fits_the_project": lst(raw_n.get("how_it_fits_the_project")),
            "evidence_used": [e for e in (raw_n.get("evidence_used") or []) if isinstance(e, dict)],
            "confidence_notes": text(raw_n.get("confidence_notes")), "open_risks": lst(raw_n.get("open_risks")),
            "what_changed_across_cycles": lst(raw_n.get("what_changed_across_cycles")), "next_actions": lst(raw_n.get("next_actions")),
        }
        for x in (raw_n.get("lessons_for_future") or [])[:5]:  # the orchestrator's own post-mortem
            if isinstance(x, dict) and text(x.get("lesson")):
                st = text(x.get("stage")).lower()
                self.run_lessons.append((st if st in ("research", "innovate", "validate") else "any", text(x.get("lesson"))))
        cited = set(bi["based_on"]) if bi else set()
        cited |= {text(e.get("finding_id")).upper() for e in narrative["evidence_used"]}
        evidence = [f for f in research["findings"] if f["id"] in cited]
        saved = self.memory.add_lessons(self.run_lessons)
        await self._log("final", "lessons", "orchestrator", {"saved": saved, "lessons": [{"stage": s, "text": t} for s, t in self.run_lessons]})
        result = {
            "session_id": self.sid, "problem": self.problem, "mode": "pipeline", "verdict": label,
            "stop_reason": stop_reason, "confidence": confidence,
            "scores": {"research": research_score, "innovate": best["scores"]["innovate"], "validate": best["scores"]["validate"],
                       "solution": best["solution_score"]},
            "brief": self.brief, "research": research, "cycles": cycles,
            "recommended_idea": bi, "validation": bv, "implementation_plan": bv["plan"] if bv else None,
            "evidence": evidence, "narrative": narrative,
            "attachments": [{k: a.get(k) for k in ("name", "kind", "size", "chars", "truncated", "note")} for a in self.attachments],
            "agents": [{**self.agents[r].describe(), "role": r} for r in ROLES],
        }
        return result
