import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from triad import gates
from triad.agents import build_pipeline_agents
from triad.agents.mock_pipeline import MockPipelineAgent, mock_page_fetcher
from triad.config import load_settings
from triad.gates import Policy
from triad.memory import Memory
from triad.pipeline import Pipeline, PipelineError

PROBLEM = "Design the fault detection layer for AI-SCADA."


async def all_ok(urls):
    return {u: "ok" for u in urls}


def roles(cls=MockPipelineAgent, **kw):
    return {r: cls(r, r.title(), "mock", **kw) for r in ("orchestrator", "researcher", "innovator", "validator")}


def make(tmp_path, agents=None, events=None, **kw):
    kw.setdefault("url_checker", all_ok)
    kw.setdefault("page_fetcher", mock_page_fetcher)
    return Pipeline(agents or roles(), Memory(str(tmp_path / "t.db")), emit=(events.append if events is not None else None), **kw)


def run(pipe):
    return asyncio.run(pipe.run(PROBLEM))


# --- stop policy -----------------------------------------------------------------------------
def test_decide_stop():
    p = Policy()
    assert gates.decide_stop([85], p) == "passed"
    assert gates.decide_stop([76], p) == "near_threshold"      # within 5 of 80
    assert gates.decide_stop([50], p) is None                  # retry
    assert gates.decide_stop([50, 51], p) == "no_progress"     # improved by < 3
    assert gates.decide_stop([50, 60], p) is None
    assert gates.decide_stop([40, 50, 60], p) == "max_attempts"


def test_weighted_score_and_penalty():
    crit = {k: {"score": 80} for k in gates.WEIGHTS["research"]}
    assert gates.weighted_score("research", crit) == 80.0
    assert gates.weighted_score("research", {"relevance": 100}) == 100.0   # skipped criteria take the mean
    assert gates.weighted_score("research", {}) == 0.0
    assert gates.mech_penalty([{}] * 2) == 20 and gates.mech_penalty([{}] * 9) == 40


# --- mechanical checks -------------------------------------------------------------------------
def test_mechanical_checks_catch_untraceable_and_unjustified():
    ideas = gates.normalize_ideas({"ideas": [{"id": "I1", "title": "x", "based_on": ["F1", "F77"],
                                              "key_assumptions": ["a"], "what_would_make_it_fail": ["b"]}]})
    types = [i["type"] for i in gates.check_ideas(ideas, {"F1"})]
    assert types == ["not_traceable"]
    v = gates.normalize_validation({"validations": [{"idea_id": "I1", "verdict": "not feasible", "red_team": ["x"]}]})
    assert v["validations"][0]["verdict"] == "NOT_FEASIBLE"
    assert "unjustified_verdict" in [i["type"] for i in gates.check_validation(v, ["I1"])]


def test_dead_source_is_flagged():
    r = gates.normalize_research({"findings": [{"claim": f"c{i}", "source_url": f"https://e.org/{i}"} for i in range(5)], "gaps": ["g"]})
    out = gates.check_research(r, Policy(), {"https://e.org/2": "dead"})
    assert [(i["type"], i["where"]) for i in out] == [("dead_source", "F3")]


def test_url_checker_never_fetches_private_hosts():
    st = asyncio.run(gates.check_urls(["http://127.0.0.1:9/x", "http://localhost/x", "ftp://example.org/a", "notaurl"]))
    assert set(st.values()) == {"invalid"}


# --- the pipeline ------------------------------------------------------------------------------
def test_pipeline_retries_weak_output_then_recommends(tmp_path):
    events = []
    res = run(make(tmp_path, events=events))
    assert res["verdict"] == "RECOMMENDED" and res["stop_reason"] == "satisfied"
    assert len(res["cycles"]) == 2 and res["recommended_idea"]["title"].endswith("(v2)")
    assert res["implementation_plan"]["milestones"]
    assert {f["id"] for f in res["evidence"]} == {"F1", "F2", "F6"}
    attempts = [(e["stage"], e["round"], e["data"]["attempt"], e["data"]["passed"]) for e in events if e["kind"] == "attempt"]
    assert attempts[:4] == [("research", 0, 1, False), ("research", 0, 2, True), ("innovate", 1, 1, False), ("innovate", 1, 2, True)]
    first = next(e["data"] for e in events if e["kind"] == "attempt")
    assert first["root_causes"] and first["fix_instruction"]            # the root cause is named and sent back
    cyc = [e["data"]["decision"] for e in events if e["kind"] == "cycle_summary"]
    assert cyc == ["run another cycle", "satisfied"]


def test_feedback_reaches_the_next_attempt_and_cycle(tmp_path):
    seen = []

    class Spy(MockPipelineAgent):
        async def _complete(self, system, user):
            seen.append(user)
            return await super()._complete(system, user)

    run(make(tmp_path, agents=roles(Spy)))
    research2 = next(u for u in seen if "TRIAD_STAGE=p_research" in u and "ROUND=2" in u)
    assert "too few sourced findings" in research2                     # root cause from attempt 1
    innov_c2 = [u for u in seen if "TRIAD_STAGE=p_innovate" in u and "EARLIER IDEAS WERE REJECTED" in u]
    assert innov_c2 and "state how operating modes are labelled" in innov_c2[0]


def test_lessons_are_saved_and_fed_to_the_next_run(tmp_path):
    seen = []

    class Spy(MockPipelineAgent):
        async def _complete(self, system, user):
            seen.append(user)
            return await super()._complete(system, user)

    run(make(tmp_path))
    mem = Memory(str(tmp_path / "t.db"))
    lessons = mem.get_lessons(10)
    assert any("exist" in l["text"] for l in lessons)
    run(make(tmp_path, agents=roles(Spy)))
    assert any("Cite only finding ids that exist" in u for u in seen if "TRIAD_STAGE=p_innovate" in u)
    assert len(mem.get_lessons(50)) == len(lessons)                    # no duplicates on the second run


def test_stops_on_no_progress_and_returns_best_attempt(tmp_path):
    class Stuck(MockPipelineAgent):
        def _gate_research(self, you, rnd, labels):
            s = {1: 60, 2: 55}.get(rnd, 50)
            return {"criteria": {n: {"score": s} for n in gates.WEIGHTS["research"]},
                    "root_causes": [{"type": "off_topic", "where": "findings", "explanation": "x"}], "fix_instruction": "fix"}

    events = []
    agents = roles(fail_first=False)
    agents["orchestrator"] = Stuck("orchestrator", "O", "mock", fail_first=False)
    res = run(make(tmp_path, agents=agents, events=events, policy=Policy(evidence_weight=0)))
    stop = next(e["data"] for e in events if e["kind"] == "stop" and e["stage"] == "research")
    assert stop["reason"] == "no_progress" and stop["attempts"] == 2
    assert stop["best_attempt"] == 1 and stop["returned"] == "best attempt" and not stop["passed"]
    assert res["scores"]["research"] == 60.0


def test_near_threshold_stops_without_retry(tmp_path):
    class Near(MockPipelineAgent):
        def _gate_research(self, you, rnd, labels):
            return {"criteria": {n: {"score": 77} for n in gates.WEIGHTS["research"]}, "root_causes": [], "fix_instruction": ""}

    events = []
    agents = roles(fail_first=False)
    agents["orchestrator"] = Near("orchestrator", "O", "mock", fail_first=False)
    run(make(tmp_path, agents=agents, events=events, policy=Policy(evidence_weight=0)))
    stop = next(e["data"] for e in events if e["kind"] == "stop" and e["stage"] == "research")
    assert stop["reason"] == "near_threshold" and stop["attempts"] == 1


def test_all_ideas_not_feasible_is_rejected(tmp_path):
    class Harsh(MockPipelineAgent):
        def _p_validate(self, you, rnd, labels):
            d = super()._p_validate(you, rnd, labels)
            d["validations"][0].update({"verdict": "NOT_FEASIBLE", "plan": None, "required_changes": [],
                                        "failing_assumptions": [{"assumption": "needs live plant data", "why": "none available"}]})
            return d

    agents = roles(fail_first=False)
    agents["validator"] = Harsh("validator", "V", "mock", fail_first=False)
    res = run(make(tmp_path, agents=agents))
    assert res["verdict"] == "REJECTED" and res["scores"]["solution"] <= 40
    assert res["stop_reason"] in ("no_progress", "max_cycles")
    assert res["validation"]["failing_assumptions"]                    # the false claim is evidenced, not just asserted


def test_dead_source_lowers_the_research_score(tmp_path):
    async def one_dead(urls):
        return {u: ("dead" if u.endswith("-1") else "ok") for u in urls}

    events = []
    run(make(tmp_path, agents=roles(fail_first=False), events=events, url_checker=one_dead, policy=Policy(evidence_weight=0)))
    a = next(e["data"] for e in events if e["kind"] == "attempt" and e["stage"] == "research")
    assert a["score"] == 78.0 and any(r["type"] == "dead_source" for r in a["root_causes"])
    assert a["urls"] == {"https://example.org/source-1": "dead"}


def test_role_that_never_answers_fails_cleanly(tmp_path):
    class Broken(MockPipelineAgent):
        async def _complete(self, system, user):
            return "I cannot help with that."

    agents = roles()
    agents["researcher"] = Broken("researcher", "R", "mock")
    with pytest.raises(PipelineError):
        run(make(tmp_path, agents=agents, policy=Policy(max_attempts=2)))


def test_build_pipeline_agents_mock_roles():
    agents = build_pipeline_agents(load_settings(), force_mock=True)
    assert list(agents) == ["orchestrator", "researcher", "innovator", "validator"]
    assert all(a.key == r for r, a in agents.items())
