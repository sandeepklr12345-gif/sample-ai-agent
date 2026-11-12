from __future__ import annotations

import json
import re
from typing import Any


def extract_json(text: str) -> dict:
    """Pull a single JSON object out of a model reply (tolerates code fences / chatter)."""
    t = (text or "").strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", t, re.S)
    if fence:
        t = fence.group(1).strip()
    try:
        obj = json.loads(t)
    except json.JSONDecodeError:
        i, j = t.find("{"), t.rfind("}")
        if i < 0 or j <= i:
            raise ValueError("no JSON object found in reply")
        try:
            obj = json.loads(t[i : j + 1])
        except json.JSONDecodeError as e:
            raise ValueError(f"invalid JSON: {e}") from e
    if not isinstance(obj, dict):
        raise ValueError("expected a JSON object")
    return obj


def text(x: Any) -> str:
    if x is None:
        return ""
    if isinstance(x, str):
        return x.strip()
    return json.dumps(x, ensure_ascii=False)


def lst(x: Any) -> list[str]:
    if x is None:
        return []
    if isinstance(x, (str, dict)):
        x = [x]
    if not isinstance(x, (list, tuple)):
        return []
    return [s for s in (text(i) for i in x) if s]


def clamp(x: Any, lo: float, hi: float, default: float | None = None) -> float:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return lo if default is None else default
    return max(lo, min(hi, v))


def compact(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, indent=1)
