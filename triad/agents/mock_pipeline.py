"""Offline stand-ins for the four pipeline roles (Orchestrator / Researcher / Innovator / Validator).

With fail_first=True the first research and innovation attempts are deliberately weak, so the
gate -> root cause -> update loop is exercised. Cycle 1's validation says FEASIBLE_WITH_CHANGES, which triggers a
second cycle whose ideas carry a "(v2)" marker and validate as FEASIBLE.
"""
from __future__ import annotations

import re

from .mock import MockAgent


def _finding(i: int, kind: str, claim: str) -> dict:
    return {"id": f"F{i}", "claim": claim, "evidence": f"Mock evidence {i}.", "source_url": f"https://example.org/source-{i}",
            "source_title": f"Mock source {i}", "confidence": "medium", "kind": kind,
            "quote": f"Mock evidence {i} states the claim in a full sentence of text.", "sub_question": f"Q{1 + i % 2}"}


async def mock_page_fetcher(url: str) -> str | None:
    """Stand-in for the web: example.org/source-N holds exactly the quote the mock researcher gives for finding N."""
    m = re.search(r"source-(\d+)$", url)
    return f"Intro. Mock evidence {m.group(1)} states the claim in a full sentence of text. Outro." if m else None


MOCK_FINDINGS = [
    _finding(1, "prior_art", "Residual-based PCA/AAKR monitoring is the industry baseline for thermal plant fault detection."),
    _finding(2, "constraint", "SCADA/historian data is polled at ~1 s or slower, with deadband compression."),
    _finding(3, "standard", "IEC 62443 requires zones/conduits and one-way flow for OT/IT boundaries."),
    _finding(4, "dataset", "Public benchmark datasets and process simulators exist for fault detection research."),
    _finding(5, "risk", "False alarms drive operators to ignore advisory systems (ISA-18.2 / EEMUA 191)."),
    _finding(6, "prior_art", "Deep autoencoders detect anomalies but struggle with operating-mode changes."),
    _finding(7, "tool", "OPC UA servers and open-source historians allow read-only data access."),
    _finding(8, "constraint", "Labelled faults are scarce, so supervised models need synthetic fault injection."),
]

PLAN = {
    "milestones": [
        {"name": "Data pipeline", "deliverable": "replay harness", "duration": "3 wk", "depends_on": ""},
        {"name": "Baseline model", "deliverable": "AAKR baseline", "duration": "4 wk", "depends_on": "Data pipeline"},
        {"name": "Mode-aware layer", "deliverable": "regime classifier", "duration": "4 wk", "depends_on": "Baseline model"},
    ],
    "tech_stack": ["Python", "scikit-learn"], "data_needed": ["public dataset"],
    "validation_metrics": [{"metric": "false alarms/shift", "target": "< 1"}],
    "risks": [{"risk": "drift", "mitigation": "retrain"}], "rollback_or_fallback": "baseline only", "effort_estimate": "3 months",
}


class MockPipelineAgent(MockAgent):
    def __init__(self, key: str, display: str, vendor: str, fail_first: bool = True):
        super().__init__(key, display, vendor)
        self.fail_first = fail_first
        self._user = ""

    async def _complete(self, system: str, user: str) -> str:
        self._user = user
        return await super()._complete(system, user)

    def _gate(self, names, rnd, bad_cause):
        good = rnd >= 2 or not self.fail_first
        s = 88 if good else 58
        return {
            "criteria": {n: {"score": s, "reason": "mock"} for n in names},
            "root_causes": [] if good else [bad_cause],
            "fix_instruction": "" if good else "Address the root cause listed and keep what was good.",
        }

    def _attached(self) -> list[str]:
        return re.findall(r"=== file: (.+?) \(", self._user)

    def _attached_quotes(self) -> list[tuple[str, str]]:
        out = []
        for name, body in re.findall(r"=== file: (.+?) \(\w+\) ===\n(.*?)\n=== end of ", self._user, re.S):
            out.append((name, " ".join(body.split()[:8])))
        return out

    def _p_brief(self, you, rnd, labels):
        return {"restated_problem": "Mock restated problem.", "sub_questions": ["What exists?", "What are the limits?"],
                "constraints": ["Advisory only", "Academic project"], "success_criteria": ["Detects faults early", "Few false alarms"],
                "research_focus": ["prior art", "datasets"], "out_of_scope": ["closed-loop control"], "rubric_notes": [],
                "source_material": [f"Key requirement from the attached document [{n}]" for n in self._attached()]}

    def _p_research(self, you, rnd, labels):
        if "ADDENDUM RESEARCH" in self._user:
            return {"summary": "Addendum.", "findings": [_finding(9, "other", "Addendum finding."), _finding(10, "other", "Another.")],
                    "prior_art": [], "real_world_constraints": [], "datasets_and_tools": [], "gaps": ["still open"]}
        n = 3 if (self.fail_first and rnd == 1) else 8
        extra = [{**_finding(20, "constraint", f"The attached document '{a}' sets a project requirement."),
                  "source_url": f"attachment:{a}", "source_title": a, "quote": q} for a, q in self._attached_quotes()[:1]]
        return {"summary": "Mock research summary.", "findings": MOCK_FINDINGS[:n] + (extra if n == 8 else []),
                "prior_art": [{"name": "AAKR", "what_it_does": "similarity-based residuals", "limitations": "mode dependent",
                               "source_url": "https://example.org/source-1"}],
                "real_world_constraints": ["no live plant access"],
                "datasets_and_tools": [{"name": "sim", "use": "faults", "url": "https://example.org/sim"}],
                "gaps": ["no verified plant false-alarm rates"]}

    def _gate_research(self, you, rnd, labels):
        return self._gate(["relevance", "evidence_quality", "coverage", "realism", "honesty"], rnd,
                          {"type": "missing_evidence", "where": "findings", "explanation": "too few sourced findings"})

    def _p_innovate(self, you, rnd, labels):
        v2 = "EARLIER IDEAS WERE REJECTED" in self._user
        bad = self.fail_first and rnd == 1 and not v2
        suffix = " (v2)" if v2 else ""

        def mk(i, title, based):
            return {"id": f"I{i}", "title": title + suffix, "concept": "Mock concept.", "novelty_vs_prior_art": "Adds mode-awareness.",
                    "based_on": based, "how_it_works": ["step 1", "step 2"], "key_assumptions": ["data available"],
                    "expected_benefit": "earlier detection", "risks": ["drift"], "what_would_make_it_fail": ["no faults to learn from"]}

        return {"ideas": [mk(1, "Mode-aware residual monitor", ["F99"] if bad else ["F1", "F2", "F6"]),
                          mk(2, "Synthetic-fault-trained detector", ["F4", "F8"])], "ranking_rationale": "mock"}

    def _gate_innovate(self, you, rnd, labels):
        return self._gate(["traceability", "novelty", "relevance", "specificity", "domain_safety"], rnd,
                          {"type": "not_traceable", "where": "I1", "explanation": "cites findings that do not exist"})

    def _p_validate(self, you, rnd, labels):
        v2 = "(v2)" in self._user
        return {"validations": [
            {"idea_id": "I1", "verdict": "FEASIBLE" if v2 else "FEASIBLE_WITH_CHANGES", "red_team": ["mode labels may be wrong"],
             "failing_assumptions": [], "required_changes": [] if v2 else ["state how operating modes are labelled"],
             "real_world_notes": "mock", "plan": PLAN},
            {"idea_id": "I2", "verdict": "NOT_FEASIBLE", "red_team": ["synthetic faults may not match real ones"],
             "failing_assumptions": [{"assumption": "synthetic faults resemble real faults", "why": "no plant data to check"}],
             "required_changes": [], "real_world_notes": "mock", "plan": None}], "best_idea_id": "I1"}

    def _gate_validate(self, you, rnd, labels):
        g = self._gate(["justification", "realism", "plan_quality", "consistency", "domain_fit"], 2, {})
        v2 = "(v2)" in self._user
        g.update({"solution_score": 88 if v2 else 68,
                  "improve_next": [] if v2 else ["define how operating modes are labelled"], "research_questions": []})
        return g

    def _p_final(self, you, rnd, labels):
        return {"headline": "Mock headline", "recommendation_summary": "Mock summary.", "why": "Mock reasons.",
                "how_it_fits_the_project": ["fits a laptop demo"],
                "evidence_used": [{"finding_id": "F1", "why_it_matters": "baseline"}],
                "confidence_notes": "mock", "open_risks": ["mode labelling"],
                "what_changed_across_cycles": ["cycle 2 added mode labelling"], "next_actions": ["build replay harness"],
                "lessons_for_future": [{"stage": "innovate", "lesson": "Cite only finding ids that exist in the research."}]}
