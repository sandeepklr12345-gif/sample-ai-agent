"""Consensus engine: evidence-weighted ranking + genuine-agreement detection.

Design principle: consensus is NOT a vote. We (1) discount self-scores, (2) penalise
proposals carrying unresolved high-severity flaws, (3) require every panelist to
ratify the *final draft* (not just a label), and (4) keep unresolved disagreements.
"""
from __future__ import annotations

from .prompts import CRITERIA
from .utils import clamp, lst, text

HIGH_FLAW_PENALTY = 0.25


def normalize_flaw(f) -> dict:
    if isinstance(f, dict):
        sev = text(f.get("severity")).lower()
        return {
            "issue": text(f.get("issue") or f.get("flaw") or f),
            "severity": sev if sev in ("low", "medium", "high") else "medium",
            "why": text(f.get("why")),
        }
    return {"issue": text(f), "severity": "medium", "why": ""}


def aggregate_scores(
    scores_by_rater: dict[str, dict],
    high_flaws: dict[str, int],
    titles: dict[str, str] | None = None,
) -> list[dict]:
    """scores_by_rater: rater_label -> {target_label -> {criterion: n, justification}}"""
    titles = titles or {}
    targets = sorted({t for s in scores_by_rater.values() if isinstance(s, dict) for t in s})
    ranking = []
    for t in targets:
        all_means, peer_means = [], []
        per_crit: dict[str, list[float]] = {c: [] for c in CRITERIA}
        for rater, s in scores_by_rater.items():
            row = s.get(t) if isinstance(s, dict) else None
            if not isinstance(row, dict):
                continue
            vals = {c: clamp(row.get(c), 1, 10, default=5) for c in CRITERIA if c in row}
            if not vals:
                continue
            m = sum(vals.values()) / len(vals)
            all_means.append(m)
            if rater != t:
                peer_means.append(m)
            for c, v in vals.items():
                per_crit[c].append(v)
        if not all_means:
            continue
        overall = sum(all_means) / len(all_means)
        peer = sum(peer_means) / len(peer_means) if peer_means else overall
        penalty = HIGH_FLAW_PENALTY * high_flaws.get(t, 0)
        ranking.append(
            {
                "label": t,
                "title": titles.get(t, ""),
                "overall": round(overall, 2),
                "peer_mean": round(peer, 2),
                "high_flaws": high_flaws.get(t, 0),
                "adjusted": round(peer - penalty, 2),
                "spread": round(max(all_means) - min(all_means), 2),
                "per_criterion": {c: round(sum(v) / len(v), 2) for c, v in per_crit.items() if v},
            }
        )
    ranking.sort(key=lambda r: r["adjusted"], reverse=True)
    return ranking


def normalize_preference(pref, own_label: str, labels: list[str]) -> str:
    p = text(pref).strip().lower()
    if p in ("own", "mine", "", own_label.lower()):
        return own_label
    if p.startswith("hybrid") or p.startswith("merge"):
        return "hybrid"
    up = p.upper()
    return up if up in labels else "hybrid"


def debate_converged(responses: dict[str, dict], labels: list[str]) -> tuple[bool, dict]:
    """responses: label -> normalized debate response. Converged iff no open disagreements
    AND everyone prefers the same outcome (a shared 'hybrid' counts)."""
    prefs = {l: normalize_preference(r.get("preferred_outcome"), l, labels) for l, r in responses.items()}
    open_items = [(l, d) for l, r in responses.items() for d in lst(r.get("open_disagreements"))]
    converged = bool(responses) and not open_items and len(set(prefs.values())) == 1
    return converged, {"preferences": prefs, "open": [{"from": l, "item": d} for l, d in open_items]}


def normalize_verdict(v: dict) -> dict:
    raw = text(v.get("verdict")).lower()
    reservations = lst(v.get("reservations"))
    blocking = lst(v.get("blocking_issues"))
    if "reject" in raw:
        verdict = "reject"
    elif "reserv" in raw or reservations:
        verdict = "endorse_with_reservations"
    else:
        verdict = "endorse"
    if blocking and verdict != "reject":
        verdict = "reject"
    return {"verdict": verdict, "reservations": reservations, "blocking_issues": blocking}


def ratification_status(verdicts: dict[str, dict]) -> str:
    """verdicts: label -> normalized verdict"""
    if not verdicts:
        return "no_consensus"
    vs = [v["verdict"] for v in verdicts.values()]
    if any(v == "reject" for v in vs):
        return "contested"
    if any(v == "endorse_with_reservations" for v in vs):
        return "consensus_with_reservations"
    return "consensus"
