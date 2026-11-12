"""Deterministic offline agents so the whole pipeline can be demoed/tested without API keys.

They parse the TRIAD_STAGE header from the prompt and return canned (but structurally
valid) JSON that simulates: three different proposals -> critiques -> a debate that
converges on a hybrid -> scoring -> a final decision with one reservation.
They are clearly flagged `mock: true` everywhere.
"""
from __future__ import annotations

import json
import re

from .base import Agent

PROPOSALS = {
    "A": {
        "title": "Centralised cloud microservices pipeline",
        "approach": "Stream all raw sensor data to a cloud microservices platform; train and serve models centrally.",
        "key_components": ["Message broker", "Feature service", "Central model serving", "Alerting service"],
        "assumptions": ["Reliable low-latency WAN link", "Cloud hosting is permitted"],
        "evidence": ["Microservices scale independently", "Central MLOps simplifies model governance"],
        "risks": ["WAN latency on time-critical faults", "Single connectivity dependency"],
        "confidence": 0.70,
    },
    "B": {
        "title": "Event-driven streaming architecture",
        "approach": "Ingest everything as an event stream (Kafka-style) with stream processors and replayable logs.",
        "key_components": ["Event log", "Stream processors", "Rules + ML consumers", "Time-series store"],
        "assumptions": ["Team can operate streaming infrastructure"],
        "evidence": ["Replayable logs enable audit and backfill", "Horizontal scaling by partition"],
        "risks": ["Operational complexity", "Latency still depends on where processors run"],
        "confidence": 0.72,
    },
    "C": {
        "title": "Hybrid edge-cloud architecture",
        "approach": "Run critical low-latency inference at the edge; send aggregates to the cloud for training and fleet analytics.",
        "key_components": ["Edge inference gateway", "Local buffer", "Cloud training pipeline", "Model registry"],
        "assumptions": ["Edge hardware can be deployed at site"],
        "evidence": ["Edge inference removes WAN from the critical path", "Cloud retains scale for training"],
        "risks": ["Edge model update governance", "Two environments to maintain"],
        "confidence": 0.78,
    },
}

FLAWS = {
    "A": [{"issue": "WAN latency on the critical detection path", "severity": "high", "why": "Fault response windows can be sub-second."}],
    "B": [{"issue": "Streaming stack is heavy to operate without a defined edge tier", "severity": "medium", "why": "Adds operational burden and does not itself fix latency."}],
    "C": [{"issue": "Edge model updates need governance and rollback", "severity": "medium", "why": "Drift between sites is hard to detect."}],
}

HYBRID = {
    "title": "Hybrid edge inference + event-driven data pipeline",
    "approach": "Critical inference at the edge; an event-driven pipeline carries telemetry to the cloud for monitoring, training and audit; a model registry governs signed edge updates with staged rollout.",
    "key_components": ["Edge inference gateway", "Event log (replayable)", "Cloud training", "Model registry with staged rollout"],
    "assumptions": ["Edge hardware available", "Streaming ops capability exists or is bought"],
    "evidence": ["Edge removes WAN from critical path", "Event log gives audit/backfill", "Registry controls drift"],
    "risks": ["Two environments", "Rollout tooling must be built"],
    "confidence": 0.85,
}

_HDR = re.compile(r"TRIAD_STAGE=(\S+) YOU=(\S+) ROUND=(\d+) LABELS=(\S*)")


class MockAgent(Agent):
    is_mock = True

    def __init__(self, key: str, display: str, vendor: str):
        self.key, self.display, self.vendor, self.model = key, display, vendor, "mock"

    async def _complete(self, system: str, user: str) -> str:
        m = _HDR.search(user)
        stage, you, rnd, labels = (m.group(1), m.group(2), int(m.group(3)), m.group(4).split(",")) if m else ("?", "-", 0, [])
        return json.dumps(getattr(self, f"_{stage}", lambda *a: {})(you, rnd, labels))

    # --- stages -----------------------------------------------------------
    def _roles(self, you, rnd, labels):
        return {
            "roles": {
                "chatgpt": {"role": "Architect & synthesizer", "focus": "decomposition and merging the final answer"},
                "gemini": {"role": "Explorer", "focus": "alternative approaches and technical research"},
                "claude": {"role": "Critical reviewer", "focus": "edge cases, weaknesses and code quality"},
            },
            "synthesizer": "chatgpt",
            "rationale": "Default split; mock coordinator.",
        }

    def _propose(self, you, rnd, labels):
        return PROPOSALS.get(you, PROPOSALS["A"])

    def _cross_exam(self, you, rnd, labels):
        return {
            "critiques": [
                {
                    "target": t,
                    "strengths": [f"Proposal {t} addresses a real part of the problem"],
                    "flaws": FLAWS[t],
                    "missing_assumptions": ["Failure-mode analysis"],
                    "better_ideas": ["Keep time-critical inference near the plant"],
                }
                for t in labels
                if t != you and t in FLAWS
            ],
            "self_revision": "Move time-critical inference to the edge and keep the cloud for training/analytics.",
        }

    def _debate(self, you, rnd, labels):
        open_items = ["Who governs and rolls back edge model updates?"] if (you == "A" and rnd < 2) else []
        return {
            "concessions": [{"point": "WAN latency is a real risk for critical faults", "accepted_because": "Peers cited sub-second response windows."}],
            "defenses": [{"point": "Central governance is valuable", "evidence": "Registry-based staged rollout preserves it."}],
            "updated_position": HYBRID,
            "preferred_outcome": "hybrid",
            "open_disagreements": open_items,
        }

    def _score(self, you, rnd, labels):
        base = {"A": 6, "B": 7, "C": 8}
        out = {}
        for l in labels:
            b = base.get(l, 6)
            out[l] = {c: b for c in ["correctness", "feasibility", "scalability", "performance", "security", "maintainability"]}
            out[l]["justification"] = f"Mock score for {l}."
        return {"scores": out}

    def _synthesize(self, you, rnd, labels):
        return {
            "recommended_solution": {
                "title": HYBRID["title"],
                "summary": HYBRID["approach"],
                "design": HYBRID["key_components"],
                "steps": ["Pilot edge gateway on one unit", "Stand up event pipeline", "Add registry + staged rollout", "Scale out"],
            },
            "why_selected": "Addresses low-latency detection (edge) and centralised scale/audit (event pipeline + cloud).",
            "agreed_points": ["Critical inference must not depend on the WAN", "Replayable event log aids audit", "Model updates need staged rollout"],
            "remaining_disagreements": [{"topic": "Edge update governance depth", "positions": "A wants central approval gates; C prefers site autonomy within limits."}],
            "risks": [{"risk": "Edge/cloud drift", "mitigation": "Signed releases, canary sites, drift monitoring"}],
            "alternatives": [{"title": "Fully centralised cloud", "when_to_prefer": "If sites have guaranteed ultra-low-latency links"}],
            "next_steps": ["Run a one-unit pilot", "Define rollback SLOs"],
        }

    def _ratify(self, you, rnd, labels):
        if you == "A":
            return {"verdict": "endorse_with_reservations", "reservations": ["Approval gates for edge updates should be explicit."], "blocking_issues": []}
        return {"verdict": "endorse", "reservations": [], "blocking_issues": []}
