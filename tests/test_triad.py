import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from triad import consensus
from triad.agents.base import Agent, AgentError
from triad.agents.mock import MockAgent
from triad.memory import Memory
from triad.orchestrator import Orchestrator, TriadError
from triad.utils import extract_json

PROBLEM = "Design a fault detection system."


def mocks():
    return {
        "chatgpt": MockAgent("chatgpt", "ChatGPT", "OpenAI"),
        "gemini": MockAgent("gemini", "Gemini", "Google"),
        "claude": MockAgent("claude", "Claude", "Anthropic"),
    }


def run(orch, problem=PROBLEM):
    return asyncio.run(orch.run(problem))


def test_extract_json_variants():
    assert extract_json('{"a": 1}') == {"a": 1}
    assert extract_json('```json\n{"a": 2}\n```') == {"a": 2}
    assert extract_json('Sure! {"a": 3} hope that helps') == {"a": 3}
    with pytest.raises(ValueError):
        extract_json("no json here")


def test_full_pipeline_mock():
    events = []
    res = run(Orchestrator(mocks(), emit=events.append, max_rounds=3))
    assert res["status"] == "consensus_with_reservations"
    assert res["debate_converged"] and res["rounds_run"] == 2  # stops early once converged
    assert [r["label"] for r in res["ranking"]][0] == "C"
    assert res["final"]["remaining_disagreements"]  # preserved, not forced away
    kinds = {e["kind"] for e in events}
    assert {"session_start", "agent_output", "ranking", "draft", "result"} <= kinds


def test_memory_persists_events():
    mem = Memory()
    res = run(Orchestrator(mocks(), mem))
    msgs = mem.messages(res["session_id"])
    assert msgs and msgs[0]["kind"] == "session_start" and msgs[-1]["kind"] == "result"
    assert mem.get_session(res["session_id"])["status"] == res["status"]


def test_max_rounds_zero_skips_debate():
    res = run(Orchestrator(mocks(), max_rounds=0))
    assert res["rounds_run"] == 0 and not res["debate_converged"]


class Dead(Agent):
    key, display, vendor, model = "gemini", "Gemini", "Google", "x"

    async def _complete(self, system, user):
        raise AgentError("boom")


def test_failed_agent_is_dropped_but_run_continues():
    agents = mocks()
    agents["gemini"] = Dead()
    events = []
    res = run(Orchestrator(agents, emit=events.append))
    assert any(e["kind"] == "agent_error" and e["agent"] == "gemini" for e in events)
    assert res["status"].startswith("consensus")


def test_too_few_agents_fails():
    agents = mocks()
    agents["gemini"] = Dead()
    agents["claude"] = type("D2", (Dead,), {"key": "claude", "display": "Claude"})()
    with pytest.raises(TriadError):
        run(Orchestrator(agents))


class Rejecter(MockAgent):
    """Rejects the first draft with a blocking issue, endorses the revision."""

    def __init__(self):
        super().__init__("claude", "Claude", "Anthropic")
        self.seen = 0

    def _ratify(self, you, rnd, labels):
        self.seen += 1
        if self.seen == 1:
            return {"verdict": "reject", "reservations": [], "blocking_issues": ["No rollback plan"]}
        return {"verdict": "endorse", "reservations": [], "blocking_issues": []}

    def _synthesize(self, you, rnd, labels):
        return super()._synthesize(you, rnd, labels)


def test_blocking_objection_triggers_revision():
    agents = mocks()
    agents["claude"] = Rejecter()
    events = []
    res = run(Orchestrator(agents, emit=events.append, max_revisions=1))
    drafts = [e for e in events if e["kind"] == "draft"]
    assert len(drafts) == 2 and drafts[1]["data"]["revision"] is True
    assert res["status"] in ("consensus", "consensus_with_reservations")


def test_unresolved_rejection_is_reported_as_contested():
    agents = mocks()

    class AlwaysReject(MockAgent):
        def _ratify(self, you, rnd, labels):
            return {"verdict": "reject", "reservations": [], "blocking_issues": ["Fundamentally unsafe"]}

    agents["claude"] = AlwaysReject("claude", "Claude", "Anthropic")
    res = run(Orchestrator(agents, max_revisions=1))
    assert res["status"] == "contested"  # honest: not forced into agreement


def test_human_gates_stop_and_reject():
    seen = []

    async def gate(name, payload):
        seen.append(name)
        if name == "final_approval":
            return {"action": "reject", "note": "not convinced"}
        return {"action": "stop", "note": "enough debate"}

    res = run(Orchestrator(mocks(), gate=gate, gate_rounds=True, gate_final=True))
    assert seen == ["after_cross_exam", "final_approval"]
    assert res["rounds_run"] == 0
    assert res["status"] == "rejected_by_human" and res["human_decision"] == "rejected"
    assert "enough debate" in res["human_notes"]


def test_human_revise_loops_once_then_approves():
    calls = []

    async def gate(name, payload):
        calls.append(name)
        if name == "final_approval" and calls.count("final_approval") == 1:
            return {"action": "revise", "note": "add cost estimate"}
        return {"action": "approve"}

    res = run(Orchestrator(mocks(), gate=gate, gate_final=True))
    assert calls.count("final_approval") == 2 and res["human_decision"] == "approved"


def test_consensus_scoring_discounts_self_scores_and_flaws():
    full = lambda n: {c: n for c in consensus.CRITERIA}
    scores = {
        "A": {"A": full(10), "B": full(5)},
        "B": {"A": full(4), "B": full(9)},
    }
    r = consensus.aggregate_scores(scores, {"A": 0, "B": 0})
    by = {x["label"]: x for x in r}
    assert by["A"]["peer_mean"] == 4 and by["A"]["overall"] == 7  # A's self-score of 10 is ignored in peer_mean
    assert by["B"]["peer_mean"] == 5
    assert r[0]["label"] == "B"
    r2 = consensus.aggregate_scores(scores, {"A": 0, "B": 8})  # 8 high flaws sink B
    assert r2[0]["label"] == "A"


def test_ratification_status():
    v = lambda x: {"verdict": x}
    assert consensus.ratification_status({"A": v("endorse"), "B": v("endorse")}) == "consensus"
    assert consensus.ratification_status({"A": v("endorse"), "B": v("endorse_with_reservations")}) == "consensus_with_reservations"
    assert consensus.ratification_status({"A": v("endorse"), "B": v("reject")}) == "contested"
    assert consensus.normalize_verdict({"verdict": "endorse", "blocking_issues": ["x"]})["verdict"] == "reject"


def test_synthesizer_prefers_real_agent_over_mock():
    agents = mocks()

    class RealStub(MockAgent):
        is_mock = False

    agents["claude"] = RealStub("claude", "Claude", "Anthropic")
    events = []
    run(Orchestrator(agents, emit=events.append))
    drafts = [e for e in events if e["kind"] == "draft"]
    assert drafts and drafts[0]["agent"] == "claude"  # not the mock ChatGPT
