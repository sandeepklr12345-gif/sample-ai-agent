"""Evidence ledger: every research finding carries a verbatim quote, and the quote is checked mechanically
against the page that was actually fetched (or the attached document). No model is asked to judge facts here.

verification status per finding
  verified     the quote is on the page (exact, or >= 85% of its word groups)
  partial      most of the quote is there (50-85%): paraphrased or stitched together
  not_found    the page was read and the quote is not on it: treated as fabricated, dropped before ideas are made
  unreachable  the page could not be read (bot wall, PDF/format we cannot read, timeout): neither rewarded nor blamed
  no_quote     the finding has no usable quote (fewer than 4 words)
"""
from __future__ import annotations

import asyncio
import io
import re
import unicodedata
from html.parser import HTMLParser
from typing import Awaitable, Callable
from urllib.parse import urljoin, urlparse

import httpx

from .gates import _is_public_host, issue

MAX_BYTES = 1_500_000
MAX_HOPS = 4
Fetcher = Callable[[str], Awaitable["str | None"]]


# --- text handling -----------------------------------------------------------------------------
class _Text(HTMLParser):
    SKIP = {"script", "style", "noscript", "svg", "template", "head"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self._skip += 1

    def handle_endtag(self, tag):
        if tag in self.SKIP and self._skip:
            self._skip -= 1

    def handle_data(self, data):
        if not self._skip:
            self.parts.append(data)


def html_to_text(raw: str) -> str:
    p = _Text()
    try:
        p.feed(raw)
    except Exception:  # noqa: BLE001 - broken markup: use what was parsed
        pass
    return " ".join(p.parts)


def norm(s: str) -> str:
    """Lower-case words only, so quotes survive punctuation, curly quotes, dashes and whitespace differences."""
    return re.sub(r"[\W_]+", " ", unicodedata.normalize("NFKC", s or "").lower()).strip()


def _grams(tokens: list[str], n: int = 4) -> set[tuple]:
    return {tuple(tokens[i:i + n]) for i in range(max(0, len(tokens) - n + 1))}


class Page:
    """A normalised page, prepared once and checked against many quotes."""

    def __init__(self, text: str):
        self.norm = " " + norm(text) + " "
        self._grams: set[tuple] | None = None

    def match(self, quote: str) -> str:
        q = norm(quote)
        toks = q.split()
        if len(toks) < 4:
            return "no_quote"
        if f" {q} " in self.norm:
            return "verified"
        if self._grams is None:
            self._grams = _grams(self.norm.split())
        qg = _grams(toks)
        frac = len(qg & self._grams) / len(qg) if qg else 0.0
        return "verified" if frac >= 0.85 else "partial" if frac >= 0.5 else "not_found"


# --- fetching (public hosts only; redirects re-checked at every hop) ------------------------------------
async def fetch_page_text(url: str, client: httpx.AsyncClient) -> str | None:
    """Readable text of a web page, or None when it cannot be read. Never touches private or loopback addresses."""
    for _ in range(MAX_HOPS):
        u = urlparse(url)
        if u.scheme not in ("http", "https") or not u.hostname:
            return None
        try:
            if not await asyncio.to_thread(_is_public_host, u.hostname):
                return None
        except OSError:
            return None
        try:
            async with client.stream("GET", url) as r:
                if r.status_code in (301, 302, 303, 307, 308) and r.headers.get("location"):
                    url = urljoin(url, r.headers["location"])
                    continue
                if r.status_code >= 400:
                    return None
                ctype = r.headers.get("content-type", "").lower()
                body = b""
                async for chunk in r.aiter_bytes():
                    body += chunk
                    if len(body) > MAX_BYTES:
                        break
        except httpx.HTTPError:
            return None
        if "pdf" in ctype or url.lower().split("?")[0].endswith(".pdf"):
            return await asyncio.to_thread(_pdf_text, body)
        if "html" in ctype or "text" in ctype or "xml" in ctype or not ctype:
            enc = "utf-8"
            m = re.search(r"charset=([\w-]+)", ctype)
            if m:
                enc = m.group(1)
            try:
                raw = body.decode(enc, "replace")
            except LookupError:
                raw = body.decode("utf-8", "replace")
            return html_to_text(raw) if "html" in ctype or "<html" in raw[:2000].lower() else raw
        return None
    return None


def _pdf_text(data: bytes) -> str | None:
    try:
        from pypdf import PdfReader

        r = PdfReader(io.BytesIO(data))
        if r.is_encrypted:
            return None
        return "\n".join((p.extract_text() or "") for p in r.pages[:40]) or None
    except Exception:  # noqa: BLE001
        return None


class PageCache:
    """One fetch per URL per run, shared by every attempt and addendum."""

    def __init__(self, fetch: Fetcher | None = None):
        self._fetch = fetch
        self._pages: dict[str, Page | None] = {}
        self._client: httpx.AsyncClient | None = None
        self._lock = asyncio.Lock()

    async def get(self, url: str) -> Page | None:
        if url in self._pages:
            return self._pages[url]
        if self._fetch is not None:
            text = await self._fetch(url)
        else:
            async with self._lock:
                if self._client is None:
                    self._client = httpx.AsyncClient(timeout=12, follow_redirects=False,
                                                     headers={"User-Agent": "Mozilla/5.0 (evidence-check)"})
            text = await fetch_page_text(url, self._client)
        page = Page(text) if text else None
        self._pages[url] = page
        return page

    async def close(self) -> None:
        if self._client:
            await self._client.aclose()


# --- the ledger ----------------------------------------------------------------------------------------------
async def verify_findings(findings: list[dict], cache: PageCache, attachments: list[dict] | None = None,
                          concurrency: int = 6) -> None:
    """Set f['verification'] on every finding (in place)."""
    docs = {a["name"]: Page(a["text"]) for a in (attachments or []) if a.get("text")}
    sem = asyncio.Semaphore(concurrency)

    async def one(f: dict):
        url = f.get("source_url", "")
        if len(norm(f.get("quote", "")).split()) < 4:
            f["verification"] = "no_quote"
            return
        if url.startswith("attachment:"):
            page = docs.get(url[len("attachment:"):].strip())
        elif url.startswith(("http://", "https://")):
            async with sem:
                page = await cache.get(url)
        else:
            page = None
        f["verification"] = page.match(f["quote"]) if page else "unreachable"

    await asyncio.gather(*(one(f) for f in findings))


def summarize(findings: list[dict], sub_questions: list[str]) -> dict:
    """Counts, coverage per brief question, and the evidence score (0-100)."""
    st = {k: 0 for k in ("verified", "partial", "not_found", "unreachable", "no_quote", "")}
    for f in findings:
        st[f.get("verification", "")] = st.get(f.get("verification", ""), 0) + 1
    checkable = st["verified"] + st["partial"] + st["not_found"] + st["no_quote"]
    ratio = (st["verified"] + 0.5 * st["partial"]) / checkable if checkable else 0.5
    qids = [re.match(r"\s*(Q\d+)", q, re.I).group(1).upper() for q in sub_questions if re.match(r"\s*Q\d+", q, re.I)]
    labelled = {f["sub_question"] for f in findings if f.get("sub_question")}
    usable = {f["sub_question"] for f in findings if f.get("verification") in ("verified", "partial", "unreachable") and f.get("sub_question")}
    uncovered = [q for q in qids if q not in usable] if qids and labelled else []
    coverage = (1 - len(uncovered) / len(qids)) if qids and labelled else 1.0
    score = round(100 * (0.6 * ratio + 0.4 * coverage), 1) if labelled or not qids else round(100 * ratio, 1)
    return {**{k: v for k, v in st.items() if k}, "checked": checkable, "ratio": round(ratio, 2),
            "coverage": round(coverage, 2), "uncovered": uncovered, "score": score}


def ledger_issues(findings: list[dict], summary: dict) -> list[dict]:
    """Root causes taken from the checks (their cost is already inside the evidence score, so penalize=False)."""
    out = []
    bad = [f["id"] for f in findings if f.get("verification") == "not_found"]
    if bad:
        out.append(issue("unsupported_claim", ", ".join(bad), "the quoted text is NOT on the cited page (likely paraphrased or "
                         "invented): replace each with a real verbatim quote from that page, or remove the finding", penalize=False))
    nq = [f["id"] for f in findings if f.get("verification") == "no_quote"]
    if nq:
        out.append(issue("missing_evidence", ", ".join(nq), "no verbatim quote (needs at least 4 words copied from the source)", penalize=False))
    part = [f["id"] for f in findings if f.get("verification") == "partial"]
    if part:
        out.append(issue("unsupported_claim", ", ".join(part), "the quote only partly matches the page: copy it exactly", penalize=False))
    if summary["uncovered"]:
        out.append(issue("missing_evidence", ", ".join(summary["uncovered"]), "no usable finding answers these brief questions", penalize=False))
    return out
