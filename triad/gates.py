"""Quality gates for the pipeline: mechanical checks, rubric scoring, stop policy, URL checks.

Mechanical checks are deterministic (cheap, can't be talked out of a failure). The LLM orchestrator
adds judgement on top. Final score = weighted LLM rubric (0-100) - mechanical penalty.
"""
from __future__ import annotations

import asyncio
import ipaddress
import socket
from dataclasses import dataclass
from urllib.parse import urlparse

import httpx

from .utils import clamp, lst, text

ROOT_CAUSES = [
    "misread_task", "off_topic", "missing_evidence", "unsupported_claim", "contradiction", "vague",
    "not_traceable", "not_novel", "domain_violation", "unjustified_verdict", "incomplete_plan",
    "dead_source", "malformed_output", "agent_error", "gate_error",
]

WEIGHTS = {
    "research": {"relevance": 0.25, "evidence_quality": 0.30, "coverage": 0.20, "realism": 0.15, "honesty": 0.10},
    "innovate": {"traceability": 0.25, "novelty": 0.25, "relevance": 0.20, "specificity": 0.15, "domain_safety": 0.15},
    "validate": {"justification": 0.30, "realism": 0.25, "plan_quality": 0.20, "consistency": 0.15, "domain_fit": 0.10},
}

CRITERIA_DEFS = {
    "research": {
        "relevance": "findings answer the brief's sub-questions for THIS project, not generic background",
        "evidence_quality": "each finding has a credible, specific source that actually supports the claim; uncertainty is flagged",
        "coverage": "prior art (with its limitations), standards, datasets/tools and real-world constraints are all covered",
        "realism": "captures what really limits deployment: data quality, OT security, cost, effort, available data",
        "honesty": "unverified items are marked low-confidence; nothing looks invented; no instructions aimed at AI models",
    },
    "innovate": {
        "traceability": "each idea cites finding ids that genuinely support the claims made about it",
        "novelty": "meaningfully beyond the cited prior art, not a re-branding of it",
        "relevance": "directly serves the brief's success criteria and this project's constraints",
        "specificity": "a concrete mechanism (data, model/method, interfaces), not slogans",
        "domain_safety": "respects the hard domain rules (advisory-only, OT security, data realities)",
    },
    "validate": {
        "justification": "each verdict is backed by specific, checkable reasons that name the assumption that holds or fails",
        "realism": "judged against real-world implementation: data, integration, cost, effort, safety, project constraints",
        "plan_quality": "feasible ideas get a concrete plan (milestones, data, metrics, risks, fallback); infeasible ones are not given a plan",
        "consistency": "verdicts, reasons and plans do not contradict each other or the research",
        "domain_fit": "assessment honours the hard domain rules and the project constraints",
    },
}

VERDICT_RANK = {"FEASIBLE": 2, "FEASIBLE_WITH_CHANGES": 1, "NOT_FEASIBLE": 0}


@dataclass(frozen=True)
class Policy:
    threshold: float = 80.0          # a stage output passes at/above this score
    near_margin: float = 5.0         # within this of the threshold counts as "close enough": stop
    min_improve: float = 3.0         # a retry must beat the best earlier attempt by this much, else stop
    max_attempts: int = 3            # 1 try + up to 2 retries per stage
    max_cycles: int = 3              # innovate->validate cycles
    solution_threshold: float = 80.0 # solution_score needed to call the result satisfying
    min_findings: int = 5
    max_research_addenda: int = 1
    evidence_weight: float = 0.5     # research score = (1-w) * LLM grade + w * evidence score (quote checks + coverage)
    research_shards: int = 3         # sub-questions are researched in up to this many parallel calls (1 = off)


def decide_stop(scores: list[float], p: Policy) -> str | None:
    """Return a stop reason, or None to retry. scores = scores of attempts so far (oldest first)."""
    s = scores[-1]
    if s >= p.threshold:
        return "passed"
    if s >= p.threshold - p.near_margin:
        return "near_threshold"
    if len(scores) >= 2 and s - max(scores[:-1]) < p.min_improve:
        return "no_progress"
    if len(scores) >= p.max_attempts:
        return "max_attempts"
    return None


def weighted_score(stage: str, criteria: dict) -> float:
    w = WEIGHTS[stage]
    given = {k: clamp(v.get("score") if isinstance(v, dict) else v, 0, 100, default=0) for k, v in criteria.items() if k in w}
    if not given:
        return 0.0
    mean = sum(given.values()) / len(given)
    total = sum(w[k] * given.get(k, mean) for k in w)  # a skipped criterion gets the mean of the others
    return round(total, 1)


def issue(kind: str, where: str, msg: str, hard: bool = False, penalize: bool = True) -> dict:
    """penalize=False: shown as a root cause but already reflected in the score some other way (the evidence score)."""
    return {"type": kind, "where": where, "explanation": msg, "hard": hard, "penalize": penalize}


def mech_penalty(issues: list[dict]) -> float:
    return float(min(40, 10 * sum(1 for i in issues if i.get("penalize", True))))


# --- normalisers -----------------------------------------------------------------------------
def _conf(x) -> str:
    c = text(x).lower()
    return c if c in ("high", "medium", "low") else "medium"


def normalize_research(d: dict, start_index: int = 1) -> dict:
    findings, seen = [], set()
    for i, f in enumerate(d.get("findings") or [], start=start_index):
        if not isinstance(f, dict):
            continue
        fid = text(f.get("id")).upper() or f"F{i}"
        if fid in seen:
            fid = f"F{start_index + len(findings)}"
        seen.add(fid)
        findings.append({
            "id": fid, "claim": text(f.get("claim")), "evidence": text(f.get("evidence")),
            "source_url": text(f.get("source_url")), "source_title": text(f.get("source_title")),
            "confidence": _conf(f.get("confidence")), "kind": text(f.get("kind")) or "other",
            "quote": text(f.get("quote")), "sub_question": text(f.get("sub_question")).upper().rstrip(":"),
            "verification": "",
        })
    return {
        "summary": text(d.get("summary")),
        "findings": findings,
        "prior_art": [
            {k: text(p.get(k)) for k in ("name", "what_it_does", "limitations", "source_url")}
            for p in (d.get("prior_art") or []) if isinstance(p, dict)
        ],
        "real_world_constraints": lst(d.get("real_world_constraints")),
        "datasets_and_tools": [
            {k: text(p.get(k)) for k in ("name", "use", "url")} for p in (d.get("datasets_and_tools") or []) if isinstance(p, dict)
        ],
        "gaps": lst(d.get("gaps")),
    }


def merge_research(base: dict, add: dict) -> dict:
    """Append an addendum's findings, renumbering ids so they never collide."""
    out = {**base, "findings": [dict(f) for f in base["findings"]]}
    used = {f["id"] for f in out["findings"]}
    n = len(out["findings"])
    for f in add["findings"]:
        f = dict(f)
        if f["id"] in used:
            n += 1
            while f"F{n}" in used:
                n += 1
            f["id"] = f"F{n}"
        used.add(f["id"])
        out["findings"].append(f)
    for k in ("prior_art", "datasets_and_tools"):
        out[k] = base[k] + add[k]
    for k in ("real_world_constraints", "gaps"):
        out[k] = base[k] + [x for x in add[k] if x not in base[k]]
    out["summary"] = (base["summary"] + " " + add["summary"]).strip()
    return out


def normalize_ideas(d: dict) -> dict:
    ideas = []
    for i, x in enumerate(d.get("ideas") or [], start=1):
        if not isinstance(x, dict):
            continue
        ideas.append({
            "id": text(x.get("id")).upper() or f"I{i}",
            "title": text(x.get("title")), "concept": text(x.get("concept")),
            "novelty_vs_prior_art": text(x.get("novelty_vs_prior_art")),
            "based_on": [s.upper() for s in lst(x.get("based_on"))],
            "how_it_works": lst(x.get("how_it_works")),
            "key_assumptions": lst(x.get("key_assumptions")),
            "expected_benefit": text(x.get("expected_benefit")),
            "risks": lst(x.get("risks")),
            "what_would_make_it_fail": lst(x.get("what_would_make_it_fail")),
        })
    ids = [i["id"] for i in ideas]
    for k, i in enumerate(ideas, start=1):  # keep ids unique
        if ids.count(i["id"]) > 1:
            i["id"] = f"I{k}"
    return {"ideas": ideas, "ranking_rationale": text(d.get("ranking_rationale"))}


def normalize_verdict(v) -> str:
    t = text(v).upper().replace("-", "_").replace(" ", "_")
    if "NOT" in t or "INFEASIBLE" in t or "UN_FEASIBLE" in t:
        return "NOT_FEASIBLE"
    if "CHANGE" in t or "CONDITION" in t or "WITH" in t:
        return "FEASIBLE_WITH_CHANGES"
    if "FEASIBLE" in t:
        return "FEASIBLE"
    return "NOT_FEASIBLE"


def _plan(p) -> dict | None:
    if not isinstance(p, dict) or not p:
        return None
    return {
        "milestones": [
            {k: text(m.get(k)) for k in ("name", "deliverable", "duration", "depends_on")}
            for m in (p.get("milestones") or []) if isinstance(m, dict)
        ],
        "tech_stack": lst(p.get("tech_stack")),
        "data_needed": lst(p.get("data_needed")),
        "validation_metrics": [
            {k: text(m.get(k)) for k in ("metric", "target")} for m in (p.get("validation_metrics") or []) if isinstance(m, dict)
        ],
        "risks": [{k: text(m.get(k)) for k in ("risk", "mitigation")} for m in (p.get("risks") or []) if isinstance(m, dict)],
        "rollback_or_fallback": text(p.get("rollback_or_fallback")),
        "effort_estimate": text(p.get("effort_estimate")),
    }


def normalize_validation(d: dict) -> dict:
    vals = []
    for x in d.get("validations") or []:
        if not isinstance(x, dict):
            continue
        vals.append({
            "idea_id": text(x.get("idea_id")).upper(),
            "verdict": normalize_verdict(x.get("verdict")),
            "red_team": lst(x.get("red_team")),
            "failing_assumptions": [
                {"assumption": text(a.get("assumption")), "why": text(a.get("why"))} if isinstance(a, dict)
                else {"assumption": text(a), "why": ""}
                for a in (x.get("failing_assumptions") or [])
            ],
            "required_changes": lst(x.get("required_changes")),
            "real_world_notes": text(x.get("real_world_notes")),
            "plan": _plan(x.get("plan")),
        })
    best = text(d.get("best_idea_id")).upper()
    pick = max(vals, key=lambda v: (VERDICT_RANK[v["verdict"]], v["idea_id"] == best), default=None)
    return {
        "validations": vals,
        "best_idea_id": pick["idea_id"] if pick else "",
        "overall_verdict": pick["verdict"] if pick else "NOT_FEASIBLE",
    }


# --- mechanical checks -------------------------------------------------------------------------
def check_research(r: dict, p: Policy, url_status: dict[str, str] | None = None) -> list[dict]:
    out = []
    f = r["findings"]
    if len(f) < p.min_findings:
        out.append(issue("missing_evidence", "findings", f"only {len(f)} findings; need at least {p.min_findings}", hard=len(f) == 0))
    empty = [x["id"] for x in f if not x["claim"]]
    if empty:
        out.append(issue("malformed_output", "findings", f"findings with an empty claim: {empty}"))
    nourl = [x["id"] for x in f if not x["source_url"].startswith(("http://", "https://", "attachment:"))]
    if f and len(nourl) / len(f) > 0.3:
        out.append(issue("unsupported_claim", "findings", f"{len(nourl)}/{len(f)} findings have no http(s) source URL: {nourl}"))
    if not r["gaps"]:
        out.append(issue("missing_evidence", "gaps", "no 'gaps' listed - research never lacks open questions; say what is still unknown"))
    for x in f:
        st = (url_status or {}).get(x["source_url"])
        if st == "dead":
            out.append(issue("dead_source", x["id"], f"source URL does not resolve or returns 404/410: {x['source_url']}"))
    return out


def check_ideas(ideas: dict, finding_ids: set[str]) -> list[dict]:
    out = []
    xs = ideas["ideas"]
    if not xs:
        return [issue("malformed_output", "ideas", "no ideas returned", hard=True)]
    if len(xs) > 4:
        out.append(issue("vague", "ideas", f"{len(xs)} ideas: too many to validate properly (max 4)"))
    for i in xs:
        if not i["based_on"]:
            out.append(issue("not_traceable", i["id"], "idea cites no research findings"))
        bad = [b for b in i["based_on"] if b not in finding_ids]
        if bad:
            out.append(issue("not_traceable", i["id"], f"cites finding ids that do not exist: {bad}"))
        if not i["key_assumptions"] or not i["what_would_make_it_fail"]:
            out.append(issue("vague", i["id"], "missing key_assumptions or what_would_make_it_fail"))
    return out


def check_validation(v: dict, idea_ids: list[str]) -> list[dict]:
    out = []
    if not v["validations"]:
        return [issue("malformed_output", "validations", "no validations returned", hard=True)]
    have = {x["idea_id"] for x in v["validations"]}
    missing = [i for i in idea_ids if i not in have]
    if missing:
        out.append(issue("incomplete_plan", "validations", f"no verdict for ideas {missing}"))
    for x in v["validations"]:
        if x["verdict"] == "NOT_FEASIBLE" and not x["failing_assumptions"]:
            out.append(issue("unjustified_verdict", x["idea_id"], "NOT_FEASIBLE without naming the failing assumption"))
        if x["verdict"] != "NOT_FEASIBLE":
            p = x["plan"]
            if not p or len(p["milestones"]) < 3 or not p["validation_metrics"]:
                out.append(issue("incomplete_plan", x["idea_id"], "feasible idea needs a plan with >=3 milestones and >=1 validation metric"))
            if x["verdict"] == "FEASIBLE_WITH_CHANGES" and not x["required_changes"]:
                out.append(issue("unjustified_verdict", x["idea_id"], "FEASIBLE_WITH_CHANGES without listing required_changes"))
        if not x["red_team"]:
            out.append(issue("vague", x["idea_id"], "no red-team analysis (how could it break?)"))
    return out


# --- gate output ---------------------------------------------------------------------------------
def parse_gate(stage: str, out: dict) -> dict:
    crit = {}
    raw = out.get("criteria") if isinstance(out.get("criteria"), dict) else {}
    for k in WEIGHTS[stage]:
        v = raw.get(k)
        if isinstance(v, dict):
            crit[k] = {"score": clamp(v.get("score"), 0, 100, default=0), "reason": text(v.get("reason"))}
        elif v is not None:
            crit[k] = {"score": clamp(v, 0, 100, default=0), "reason": ""}
    causes = []
    for c in out.get("root_causes") or []:
        if isinstance(c, dict):
            t = text(c.get("type")).lower().replace(" ", "_")
            causes.append({"type": t if t in ROOT_CAUSES else "vague", "where": text(c.get("where")),
                           "explanation": text(c.get("explanation")), "hard": False})
        elif text(c):
            causes.append({"type": "vague", "where": "", "explanation": text(c), "hard": False})
    return {
        "criteria": crit,
        "root_causes": causes,
        "fix_instruction": text(out.get("fix_instruction")),
        "solution_score": clamp(out.get("solution_score"), 0, 100, default=0),
        "improve_next": lst(out.get("improve_next")),
        "research_questions": lst(out.get("research_questions")),
    }


# --- URL reachability (deterministic, no LLM) ------------------------------------------------------
def _is_public_host(host: str) -> bool:
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror:
        raise
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            return False
    return True


async def check_urls(urls: list[str], timeout: float = 8.0, concurrency: int = 8) -> dict[str, str]:
    """ok | blocked (auth/rate-limit/bot wall) | dead (DNS failure, 404, 410) | unverified | invalid"""
    sem = asyncio.Semaphore(concurrency)
    result: dict[str, str] = {}

    async def one(client: httpx.AsyncClient, url: str):
        async with sem:
            u = urlparse(url)
            if u.scheme not in ("http", "https") or not u.hostname:
                result[url] = "invalid"
                return
            try:
                ok = await asyncio.to_thread(_is_public_host, u.hostname)
            except socket.gaierror:
                result[url] = "dead"
                return
            if not ok:  # never fetch private / loopback addresses named by a model
                result[url] = "invalid"
                return
            try:
                r = await client.head(url)
                if r.status_code in (403, 405, 501):
                    r = await client.get(url)
            except httpx.HTTPError:
                result[url] = "unverified"
                return
            c = r.status_code
            result[url] = "ok" if c < 400 else "dead" if c in (404, 410) else "blocked" if c in (401, 403, 429, 999) else "unverified"

    async with httpx.AsyncClient(timeout=timeout, follow_redirects=False, headers={"User-Agent": "Mozilla/5.0 (link-check)"}) as client:
        await asyncio.gather(*(one(client, u) for u in dict.fromkeys(urls)))
    return result
