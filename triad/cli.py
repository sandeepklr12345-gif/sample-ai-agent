"""Terminal front-end:  python -m triad "your problem" [--rounds 2] [--mock] [--approve-rounds] [--approve-final]"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys

from pathlib import Path

from .agents import AgentError, build_agents, build_pipeline_agents
from .agents.mock_pipeline import mock_page_fetcher
from .attachments import MAX_FILES, AttachmentError, Store, docs_block, make_image_reader
from .config import load_settings
from .gates import Policy
from .memory import Memory
from .orchestrator import Orchestrator, TriadError
from .pipeline import Pipeline, PipelineError, load_profile


def _p(s: str = "") -> None:
    try:
        sys.stdout.write(s + "\n")
    except UnicodeEncodeError:  # legacy Windows code page (e.g. when piped): show ? for what it cannot print
        enc = sys.stdout.encoding or "ascii"
        sys.stdout.write((s + "\n").encode(enc, "replace").decode(enc))
    sys.stdout.flush()


def _first(s: str, n: int = 160) -> str:
    s = " ".join(str(s).split())
    return s if len(s) <= n else s[: n - 1] + "…"


def render_event(ev: dict, names: dict[str, str]) -> None:
    k, who, d = ev["kind"], names.get(ev["agent"], ev["agent"] or ""), ev["data"] or {}
    if k == "session_start":
        _p(f"\nTRIAD AI session {d['session_id']}")
        for a in d["agents"]:
            _p(f"  [{a['label']}] {a['display']:<8} {a['vendor']:<10} {'MOCK (no API key)' if a['mock'] else a['model']}")
    elif k == "stage_start":
        _p(f"\n== {d['title']} " + "=" * max(3, 60 - len(d["title"])))
    elif k == "roles":
        for key, r in d["roles"].items():
            _p(f"  {names.get(key, key)}: {r['role']}")
        _p(f"  synthesizer: {names.get(d['synthesizer'], d['synthesizer'])}")
    elif k == "agent_error":
        _p(f"  ! {who}: {d['error']}")
    elif k == "info":
        _p(f"  · {d['message']}")
    elif k == "agent_output":
        st = ev["stage"]
        if st == "propose":
            _p(f"  {who} [{d['label']}] {d['title']}  (conf {d['confidence']})\n      {_first(d['approach'])}")
        elif st == "cross_exam":
            for c in d["critiques"]:
                worst = next((f["issue"] for f in c["flaws"] if f["severity"] == "high"), None) or (c["flaws"][0]["issue"] if c["flaws"] else "-")
                _p(f"  {who} → {c['target']}: {_first(worst, 110)}")
        elif st == "debate":
            pos = d["updated_position"]
            _p(f"  {who} prefers {d['preferred_outcome']!s}; position: {pos['title']}")
            for o in d["open_disagreements"]:
                _p(f"      open: {_first(o, 120)}")
        elif st == "score":
            _p(f"  {who} scored {', '.join(d['scores'])}")
        elif st == "ratify":
            _p(f"  {who}: {d['verdict']}" + "".join(f"\n      - {_first(x, 120)}" for x in d["reservations"] + d["blocking_issues"]))
    elif k == "round_summary":
        _p(f"  → converged: {d['converged']}  prefs: {d['preferences']}")
    elif k == "ranking":
        for r in d["ranking"]:
            _p(f"  {r['label']} {r['title'][:44]:<44} adj {r['adjusted']:>5}  peer {r['peer_mean']:>5}  high-flaws {r['high_flaws']}")
    elif k == "draft":
        _p(f"  draft by {who}: {d['recommended_solution']['title']}")
    elif k == "status":
        _p(f"  → ratification: {d['status']}")


def render_result(res: dict) -> None:
    f = res["final"]
    rs = f["recommended_solution"]
    _p("\n" + "#" * 70)
    _p(f"FINAL DECISION  [{res['status']}]  (debate converged: {res['debate_converged']}, rounds: {res['rounds_run']})")
    _p("#" * 70)
    _p(f"\n{rs['title']}\n{rs['summary']}\n")
    for title, items in (("Design", rs["design"]), ("Steps", rs["steps"]), ("Agreed", f["agreed_points"]), ("Next steps", f["next_steps"])):
        if items:
            _p(f"{title}:")
            [_p(f"  - {i}") for i in items]
    _p(f"\nWhy selected: {f['why_selected']}")
    if f["remaining_disagreements"]:
        _p("\nRemaining disagreements:")
        [_p(f"  - {d['topic']}: {d['positions']}") for d in f["remaining_disagreements"]]
    if f["risks"]:
        _p("\nRisks:")
        [_p(f"  - {d['risk']}  → {d['mitigation']}") for d in f["risks"]]
    if f["alternatives"]:
        _p("\nAlternatives:")
        [_p(f"  - {d['title']}: {d['when_to_prefer']}") for d in f["alternatives"]]
    res_ = [(v["agent"], r) for v in res["ratification"].values() for r in v["reservations"]]
    if res_:
        _p("\nPanelist reservations:")
        [_p(f"  - {a}: {r}") for a, r in res_]


async def _cli_gate(name: str, payload: dict) -> dict:
    loop = asyncio.get_running_loop()
    if name == "final_approval":
        prompt = "\nApprove final decision? [a]pprove / [r]evise (add note) / re[j]ect: "
    else:
        prompt = f"\n[{name}] [c]ontinue / [s]top debate / add a guidance note: "
    ans = (await loop.run_in_executor(None, input, prompt)).strip()
    low = ans.lower()
    if name == "final_approval":
        if low in ("", "a", "approve"):
            return {"action": "approve"}
        if low in ("j", "reject"):
            return {"action": "reject"}
        note = input("Revision note: ").strip() if low in ("r", "revise") else ans
        return {"action": "revise", "note": note}
    if low in ("", "c", "continue"):
        return {"action": "continue"}
    if low in ("s", "stop"):
        return {"action": "stop"}
    return {"action": "continue", "note": ans}


def render_pipeline_event(ev: dict) -> None:
    k, d, st = ev["kind"], ev["data"] or {}, ev["stage"]
    if k == "session_start":
        _p(f"\nTRIAD AI pipeline session {d['session_id']}")
        for a in d["agents"]:
            _p(f"  {a['role']:<13} {a['display']:<24} {'MOCK' if a.get('mock') else a['model']}")
        if d["lessons"]:
            _p(f"  {len(d['lessons'])} lesson(s) from earlier runs will be applied")
    elif k == "stage_start":
        _p(f"\n== {d['title']} " + "=" * max(3, 66 - len(d["title"])))
    elif k == "info":
        _p(f"  · {d['message']}")
    elif k == "agent_output":
        o = d["output"]
        if st == "brief":
            _p(f"  {_first(o.get('restated_problem', ''), 200)}")
            for q in o.get("sub_questions", [])[:6]:
                _p(f"    ? {_first(q, 130)}")
        elif st == "research":
            _p(f"  attempt {d['attempt']}: {len(o['findings'])} findings")
            for f in o["findings"][:12]:
                _p(f"    {f['id']:<4} [{f['kind']}] {_first(f['claim'], 100)}")
        elif st == "innovate":
            _p(f"  attempt {d['attempt']}:")
            for i in o["ideas"]:
                _p(f"    {i['id']} {_first(i['title'], 90)}  (from {', '.join(i['based_on']) or '-'})")
        elif st == "validate":
            _p(f"  attempt {d['attempt']}:")
            for x in o["validations"]:
                why = x["failing_assumptions"][0]["assumption"] if x["failing_assumptions"] else (x["required_changes"][0] if x["required_changes"] else "")
                _p(f"    {x['idea_id']} {x['verdict']}" + (f"  - {_first(why, 100)}" if why else ""))
    elif k == "attempt":
        mark = "PASS" if d["passed"] else "below threshold"
        _p(f"  → gate: {d['score']}/100 ({mark}, need {d['threshold']})")
        ev_ = d.get("evidence")
        if ev_:
            _p(f"      quote check: {ev_.get('verified', 0)} verified, {ev_.get('partial', 0)} partial, {ev_.get('not_found', 0)} not found, "
               f"{ev_.get('unreachable', 0)} unreadable; coverage {int(ev_['coverage'] * 100)}%; evidence score {ev_['score']}")
        for rc in d["root_causes"][:5]:
            _p(f"      root cause [{rc['type']}] {rc['where']}: {_first(rc['explanation'], 120)}")
        if d["fix_instruction"] and not d["passed"]:
            _p(f"      fix: {_first(d['fix_instruction'], 160)}")
        for u, s in (d.get("urls") or {}).items():
            _p(f"      source {s}: {_first(u, 100)}")
    elif k == "stop":
        _p(f"  ■ {d['stage']} stopped: {d['reason']} after {d['attempts']} attempt(s); using {d['returned']} "
           f"(#{d['best_attempt']}, {d['best_score']})")
    elif k == "cycle_summary":
        _p(f"  ◆ cycle {d['cycle']}: {d['verdict']}, solution {d['solution_score']}/100 → {d['decision']}")
        for x in d["improve_next"][:4]:
            _p(f"      improve: {_first(x, 130)}")
    elif k == "lessons":
        _p(f"  {d['saved']} new lesson(s) saved for future runs")
    elif k == "fatal":
        _p(f"  !! {d['message']}")


def render_pipeline_result(res: dict) -> None:
    n, idea, v = res["narrative"], res["recommended_idea"], res["validation"]
    _p("\n" + "#" * 72)
    _p(f"VERDICT: {res['verdict']}   confidence {res['confidence']}/100   (stopped: {res['stop_reason']}, cycles: {len(res['cycles'])})")
    _p("#" * 72)
    s = res["scores"]
    _p(f"scores  research {s['research']}  innovation {s['innovate']}  validation {s['validate']}  solution {s['solution']}")
    if n["headline"]:
        _p(f"\n{n['headline']}")
    if idea:
        _p(f"\nIdea {idea['id']}: {idea['title']}\n{idea['concept']}")
    for title, body in (("Summary", n["recommendation_summary"]), ("Why", n["why"]), ("Confidence notes", n["confidence_notes"])):
        if body:
            _p(f"\n{title}: {body}")
    if v:
        _p(f"\nValidator verdict: {v['verdict']}")
        for label, items in (("Required changes", v["required_changes"]), ("Red team", v["red_team"])):
            if items:
                _p(f"{label}:")
                [_p(f"  - {i}") for i in items]
        for a in v["failing_assumptions"]:
            _p(f"  failing assumption: {a['assumption']} - {a['why']}")
    plan = res["implementation_plan"]
    if plan:
        _p("\nImplementation plan:")
        for m in plan.get("milestones", []):
            _p(f"  - {m.get('name')} ({m.get('duration')}): {m.get('deliverable')}")
        for key, label in (("tech_stack", "Stack"), ("data_needed", "Data")):
            if plan.get(key):
                _p(f"  {label}: {', '.join(map(str, plan[key]))}")
        for m in plan.get("validation_metrics", []):
            _p(f"  metric: {m.get('metric')} → {m.get('target')}")
    for title, items in (("Open risks", n["open_risks"]), ("Changed across cycles", n["what_changed_across_cycles"]),
                         ("Next actions", n["next_actions"])):
        if items:
            _p(f"\n{title}:")
            [_p(f"  - {i}") for i in items]
    if res["evidence"]:
        _p("\nEvidence:")
        [_p(f"  {f['id']} {_first(f['claim'], 100)}\n       {f['source_url']}") for f in res["evidence"]]


def load_attachments(paths: list[str] | None, settings) -> list[dict]:
    if not paths:
        return []
    store = Store(settings.uploads_dir)
    recs = []
    for p in paths[:MAX_FILES]:
        pth = Path(p)
        recs.append(store.save(pth.name, pth.read_bytes()))
    _p(f"Attached {len(recs)} file(s): " + ", ".join(r["name"] for r in recs))
    return store.load([r["id"] for r in recs])


async def pipeline_main(args, settings, modes) -> int:
    try:
        agents = build_pipeline_agents(settings, force_mock=args.mock, modes=modes, allow_manual=True)
    except AgentError as e:
        _p(f"Cannot start: {e}")
        return 2
    policy = Policy(threshold=args.threshold, solution_threshold=args.threshold,
                    max_attempts=args.max_attempts, max_cycles=args.max_cycles,
                    research_shards=settings.research_shards, evidence_weight=settings.evidence_weight)
    all_mock = all(getattr(a, "is_mock", False) for a in agents.values())

    async def no_check(urls):  # mock sources are made up; don't hit the network for them
        return {u: "ok" for u in urls}

    pipe = Pipeline(agents, Memory(settings.db_path), emit=render_pipeline_event, policy=policy,
                    profile=load_profile(args.profile), url_checker=no_check if all_mock else None,
                    timeout=max(settings.timeout_s * 3, 900),
                    image_reader=make_image_reader(settings.innovator_model, mock=all_mock),
                    page_fetcher=mock_page_fetcher if all_mock else None)
    try:
        atts = load_attachments(args.attach, settings)
    except (OSError, AttachmentError) as e:
        _p(f"Cannot attach: {e}")
        return 2
    try:
        res = await pipe.run(args.problem or sys.stdin.read(), atts)
    except PipelineError as e:
        _p(f"\nFAILED: {e}")
        return 2
    render_pipeline_result(res)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            json.dump(res, fh, indent=2, ensure_ascii=False)
        _p(f"\nFull report written to {args.out}")
    return 0


async def amain(args) -> int:
    settings = load_settings()
    modes = dict(p.split("=", 1) for p in args.modes.split(",") if "=" in p) if args.modes else None
    if args.mode == "pipeline":
        return await pipeline_main(args, settings, modes)
    try:
        agents = build_agents(settings, force_mock=args.mock, modes=modes, allow_manual=True)
    except AgentError as e:
        _p(f"Cannot start: {e}")
        return 2
    names = {k: a.display for k, a in agents.items()}
    interactive = args.approve_rounds or args.approve_final
    orch = Orchestrator(
        agents,
        Memory(settings.db_path),
        emit=lambda ev: render_event(ev, names),
        gate=_cli_gate if interactive else None,
        max_rounds=args.rounds,
        gate_rounds=args.approve_rounds,
        gate_final=args.approve_final,
        timeout=settings.timeout_s * 2,
    )
    problem = args.problem or sys.stdin.read()
    try:
        problem += docs_block([a for a in load_attachments(args.attach, settings) if a["kind"] != "image"], 12_000)
    except (OSError, AttachmentError) as e:
        _p(f"Cannot attach: {e}")
        return 2
    try:
        res = await orch.run(problem)
    except TriadError as e:
        _p(f"\nFAILED: {e}")
        return 2
    render_result(res)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            json.dump(res, fh, indent=2, ensure_ascii=False)
        _p(f"\nFull report written to {args.out}")
    return 0


def main() -> None:
    ap = argparse.ArgumentParser(prog="triad", description="TRIAD AI - three AIs, one decision")
    ap.add_argument("problem", nargs="?", help="the problem to solve (or pipe via stdin)")
    ap.add_argument("--mode", choices=("pipeline", "panel"), default="pipeline",
                    help="pipeline = orchestrator/research/innovate/validate roles (default); panel = three-way debate")
    ap.add_argument("--threshold", type=float, default=80, help="pipeline: gate pass score 0-100 (default 80)")
    ap.add_argument("--max-attempts", type=int, default=3, help="pipeline: attempts per stage (default 3)")
    ap.add_argument("--max-cycles", type=int, default=3, help="pipeline: innovate/validate cycles (default 3)")
    ap.add_argument("--attach", nargs="+", metavar="FILE",
                    help="files for the researcher: pdf, docx, pptx, txt/md/csv/json, png/jpg (up to 8)")
    ap.add_argument("--profile", default="ai_scada", help="pipeline: project profile in triad/profiles (default ai_scada)")
    ap.add_argument("--rounds", type=int, default=2, help="panel: max debate rounds (default 2)")
    ap.add_argument("--mock", action="store_true", help="force offline mock agents")
    ap.add_argument("--modes", help="per-agent mode, e.g. claude=cli,chatgpt=manual,gemini=manual "
                                    "(api | cli | manual | mock | auto)")
    ap.add_argument("--approve-rounds", action="store_true", help="human checkpoint between rounds")
    ap.add_argument("--approve-final", action="store_true", help="human approval of the final decision")
    ap.add_argument("--out", help="write the full JSON report here")
    sys.exit(asyncio.run(amain(ap.parse_args())))


if __name__ == "__main__":
    main()
