"""Prompt builders. Every user prompt starts with a machine-readable header line
(TRIAD_STAGE=... YOU=... ROUND=... LABELS=...) which the mock agents parse.

Peer proposals are anonymised as labels (A/B/C) so agents judge ideas, not brands.
"""
from __future__ import annotations

from .utils import compact

CRITERIA = ["correctness", "feasibility", "scalability", "performance", "security", "maintainability"]

PROPOSAL_SCHEMA = (
    '{"title": str, "approach": str (concise summary of the solution), '
    '"key_components": [str], "assumptions": [str], '
    '"evidence": [str] (verifiable facts, standards, benchmarks or short reasoning steps), '
    '"risks": [str], "confidence": number 0-1}'
)


def header(stage: str, you: str, rnd: int, labels: list[str]) -> str:
    return f"TRIAD_STAGE={stage} YOU={you} ROUND={rnd} LABELS={','.join(labels)}"


def system_prompt(display: str, role: str, focus: str) -> str:
    return (
        f"You are {display}, one of three independent AI experts on a decision panel (TRIAD AI).\n"
        f"Your secondary responsibility: {role} - {focus}\n\n"
        "Rules:\n"
        "- Be rigorous and concise. State assumptions explicitly and back claims with verifiable "
        "evidence (facts, standards, calculations, known failure modes). Give short justifications, "
        "NOT a dump of your private reasoning.\n"
        "- Do not defer to the other panelists out of politeness, and do not dig in out of pride. "
        "Change your position only when shown a stronger argument or evidence, and say so explicitly.\n"
        "- Agreement is not a vote: three experts can be wrong together. Prefer arguments that can be "
        "verified, and preserve real disagreements instead of papering over them.\n"
        "- Reply with ONE JSON object matching the requested schema and nothing else."
    )


def _notes(notes: list[str]) -> str:
    if not notes:
        return ""
    return "\nOPERATOR GUIDANCE (binding constraints from the human in charge):\n- " + "\n- ".join(notes) + "\n"


def roles_prompt(problem: str, keys: list[str]) -> tuple[str, str]:
    sys = "You are the TRIAD AI panel coordinator. Reply with ONE JSON object only."
    user = (
        f"{header('roles', '-', 0, [])}\n\n"
        f"PROBLEM:\n{problem}\n\n"
        f"Assign each panelist a secondary responsibility that suits THIS problem. Panelists: {keys}.\n"
        "Every panelist also solves the problem independently; the role only adds a lens.\n"
        'Schema: {"roles": {"<panelist>": {"role": str, "focus": str}}, '
        '"synthesizer": "<panelist best suited to merge the final answer>", "rationale": str}'
    )
    return sys, user


def propose(problem: str, you: str, labels: list[str], notes: list[str]) -> str:
    return (
        f"{header('propose', you, 0, labels)}\n\n"
        f"PROBLEM:\n{problem}\n{_notes(notes)}\n"
        "STAGE 1 - INDEPENDENT PROPOSAL. You have NOT seen the other panelists' work. "
        "Produce your best standalone solution.\n"
        f"Schema: {PROPOSAL_SCHEMA}"
    )


def _positions_block(positions: dict[str, dict], you: str) -> str:
    out = []
    for label in sorted(positions):
        tag = f"PROPOSAL {label}" + (" (YOURS)" if label == you else "")
        p = {k: v for k, v in positions[label].items() if k != "agent"}
        out.append(f"--- {tag} ---\n{compact(p)}")
    return "\n\n".join(out)


def cross_exam(problem: str, you: str, labels: list[str], positions: dict, notes: list[str]) -> str:
    others = [l for l in labels if l != you]
    return (
        f"{header('cross_exam', you, 0, labels)}\n\n"
        f"PROBLEM:\n{problem}\n{_notes(notes)}\n"
        f"{_positions_block(positions, you)}\n\n"
        f"STAGE 2 - CROSS-EXAMINATION. Critically evaluate proposals {others}. For each: what is "
        "technically wrong, which assumptions are missing or unrealistic, is there a better approach, "
        "what are the limits? Also credit genuine strengths. Then say how you would change YOUR OWN "
        "proposal after reading theirs.\n"
        'Schema: {"critiques": [{"target": "<label>", "strengths": [str], '
        '"flaws": [{"issue": str, "severity": "low"|"medium"|"high", "why": str}], '
        '"missing_assumptions": [str], "better_ideas": [str]}], "self_revision": str}'
    )


def debate(
    problem: str,
    you: str,
    labels: list[str],
    rnd: int,
    positions: dict,
    against_me: list[dict],
    open_items: list[str],
    notes: list[str],
) -> str:
    return (
        f"{header('debate', you, rnd, labels)}\n\n"
        f"PROBLEM:\n{problem}\n{_notes(notes)}\n"
        f"CURRENT POSITIONS:\n{_positions_block(positions, you)}\n\n"
        f"CRITIQUES / OBJECTIONS AIMED AT YOUR PROPOSAL:\n{compact(against_me) if against_me else '(none)'}\n\n"
        f"OTHER OPEN DISAGREEMENTS IN THE PANEL:\n{compact(open_items) if open_items else '(none)'}\n\n"
        f"STAGE 3 - DEBATE (round {rnd}). Respond to the objections: concede what is right, defend what "
        "is wrong with evidence, and update your position (you may adopt a hybrid or switch to another "
        "proposal if it is genuinely better). List only disagreements that are STILL unresolved.\n"
        'Schema: {"concessions": [{"point": str, "accepted_because": str}], '
        '"defenses": [{"point": str, "evidence": str}], '
        '"updated_position": {"title": str, "approach": str, "key_components": [str], '
        '"assumptions": [str], "evidence": [str], "risks": [str], "confidence": number 0-1}, '
        '"preferred_outcome": "<a proposal label>"|"own"|"hybrid", '
        '"open_disagreements": [str]}'
    )


def score(problem: str, you: str, labels: list[str], positions: dict, notes: list[str]) -> str:
    return (
        f"{header('score', you, 0, labels)}\n\n"
        f"PROBLEM:\n{problem}\n{_notes(notes)}\n"
        f"FINAL POSITIONS AFTER DEBATE:\n{_positions_block(positions, you)}\n\n"
        "STAGE 4 - EVALUATION. Score EVERY proposal (including your own) from 1 to 10 on each criterion: "
        f"{CRITERIA}. Be honest and calibrated; justify each proposal in one or two sentences.\n"
        'Schema: {"scores": {"<label>": {"correctness": n, "feasibility": n, "scalability": n, '
        '"performance": n, "security": n, "maintainability": n, "justification": str}}}'
    )


def synthesize(
    problem: str,
    labels: list[str],
    positions: dict,
    ranking: list[dict],
    open_items: list[str],
    notes: list[str],
    blocking: list[str] | None = None,
    previous: dict | None = None,
) -> tuple[str, str]:
    sys = (
        "You are the synthesizer of a three-expert AI panel. Merge the strongest, best-supported ideas "
        "into ONE recommended solution. Do not average blindly and do not hide disagreements. "
        "Reply with ONE JSON object only."
    )
    revise = ""
    if previous is not None:
        revise = (
            f"\nYOUR PREVIOUS DRAFT:\n{compact(previous)}\n\nBLOCKING OBJECTIONS TO RESOLVE "
            f"(from panelists / operator):\n{compact(blocking or [])}\n"
        )
    user = (
        f"{header('synthesize', '-', 0, labels)}\n\n"
        f"PROBLEM:\n{problem}\n{_notes(notes)}\n"
        f"FINAL POSITIONS:\n{_positions_block(positions, '-')}\n\n"
        f"EVIDENCE-WEIGHTED RANKING (peer scores minus penalty for high-severity flaws):\n{compact(ranking)}\n\n"
        f"UNRESOLVED DISAGREEMENTS:\n{compact(open_items) if open_items else '(none)'}\n{revise}\n"
        "STAGE 5 - FINAL DECISION. Produce the consolidated, evidence-based solution.\n"
        'Schema: {"recommended_solution": {"title": str, "summary": str, "design": [str], "steps": [str]}, '
        '"why_selected": str, "agreed_points": [str], '
        '"remaining_disagreements": [{"topic": str, "positions": str}], '
        '"risks": [{"risk": str, "mitigation": str}], '
        '"alternatives": [{"title": str, "when_to_prefer": str}], "next_steps": [str]}'
    )
    return sys, user


def ratify(problem: str, you: str, labels: list[str], draft: dict) -> str:
    return (
        f"{header('ratify', you, 0, labels)}\n\n"
        f"PROBLEM:\n{problem}\n\n"
        f"DRAFT FINAL DECISION:\n{compact(draft)}\n\n"
        "STAGE 5b - RATIFICATION. Review the draft critically against your own expertise. Do NOT endorse "
        "it just because it is consensus-shaped. Use 'reject' only for a blocking technical problem.\n"
        'Schema: {"verdict": "endorse"|"endorse_with_reservations"|"reject", '
        '"reservations": [str], "blocking_issues": [str]}'
    )
