import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from triad import verify
from triad.agents import mock_pipeline
from triad.agents.mock_pipeline import MockPipelineAgent, mock_page_fetcher
from triad.gates import Policy
from triad.memory import Memory
from triad.pipeline import Pipeline
from triad.pipeline_prompts import _repair_note, research

QUOTE = "Drum level trips are set at three seconds with a two out of three vote"
PAGE = "<html><head><title>x</title><script>var a=1</script></head><body><p>Intro text. " + QUOTE + ". More text.</p></body></html>"


def run(coro):
    return asyncio.run(coro)


def test_html_to_text_skips_scripts():
    t = verify.html_to_text(PAGE)
    assert QUOTE in t and "var a" not in t


def test_match_exact_fuzzy_missing_and_short():
    page = verify.Page(verify.html_to_text(PAGE))
    assert page.match(QUOTE.upper() + "!!") == "verified"                      # case and punctuation do not matter
    assert page.match("Drum level trips are set at three seconds with a two out of three majority vote") in ("verified", "partial")
    assert page.match("The reactor core coolant pump bearing temperature limit is seventy degrees") == "not_found"
    assert page.match("too short") == "no_quote"


def test_verify_findings_each_status():
    async def fetch(url):
        return None if "dead" in url else PAGE

    fs = [{"id": "F1", "source_url": "https://a.org/ok", "quote": QUOTE},
          {"id": "F2", "source_url": "https://a.org/ok", "quote": "Nothing like this sentence appears anywhere on that page at all"},
          {"id": "F3", "source_url": "https://a.org/dead", "quote": QUOTE},
          {"id": "F4", "source_url": "https://a.org/ok", "quote": ""},
          {"id": "F5", "source_url": "attachment:plan.txt", "quote": "feedwater pump A trips on low suction pressure"},
          {"id": "F6", "source_url": "attachment:missing.txt", "quote": QUOTE}]
    docs = [{"name": "plan.txt", "text": "Notes: feedwater pump A trips on low suction pressure after 5 s."}]
    run(verify.verify_findings(fs, verify.PageCache(fetch), docs))
    assert [f["verification"] for f in fs] == ["verified", "not_found", "unreachable", "no_quote", "verified", "unreachable"]


def test_page_cache_fetches_each_url_once():
    calls = []

    async def fetch(url):
        calls.append(url)
        return PAGE

    async def go():
        c = verify.PageCache(fetch)
        await asyncio.gather(c.get("https://a.org/x"), c.get("https://a.org/x"))
        await c.get("https://a.org/x")

    run(go())
    assert len(calls) <= 2 and len(set(calls)) == 1


def test_fetcher_refuses_private_hosts():
    class Boom:
        def stream(self, *a, **k):
            raise AssertionError("must not connect")

    for u in ("http://127.0.0.1/x", "http://localhost/x", "http://169.254.169.254/latest", "file:///etc/passwd", "ftp://a.org/x"):
        assert run(verify.fetch_page_text(u, Boom())) is None


def test_summary_coverage_and_issues():
    fs = [{"id": "F1", "verification": "verified", "sub_question": "Q1"},
          {"id": "F2", "verification": "not_found", "sub_question": "Q2"},
          {"id": "F3", "verification": "partial", "sub_question": "Q1"}]
    s = verify.summarize(fs, ["Q1: a", "Q2: b", "Q3: c"])
    assert s["verified"] == 1 and s["not_found"] == 1 and s["uncovered"] == ["Q2", "Q3"] and 0 < s["score"] < 100
    kinds = {i["type"] for i in verify.ledger_issues(fs, s)}
    assert kinds == {"unsupported_claim", "missing_evidence"}
    assert not any(i["penalize"] for i in verify.ledger_issues(fs, s))
    assert verify.summarize([{"id": "F1", "verification": "unreachable"}], [])["score"] == 70.0   # unreadable pages: neutral ratio, nothing to cover


def test_repair_note_keeps_verified_and_names_failures():
    prev = {"findings": [{"id": "F1", "verification": "verified"}, {"id": "F2", "verification": "not_found"},
                         {"id": "F3", "verification": "unreachable"}], "ledger": {"uncovered": ["Q3"]}}
    note = _repair_note(prev)
    assert "REPAIR MODE" in note and "F1" in note and "F2 (not_found)" in note and "Q3" in note
    assert _repair_note(None) == "" and _repair_note({"findings": [{"id": "F1"}]}) == ""
    assert "SHARD" in research(1, {"sub_questions": ["Q1: a", "Q2: b"]}, "", [], [], None, shard=["Q2: b"])


# --- inside the pipeline --------------------------------------------------------------------------------
async def ok(urls):
    return {u: "ok" for u in urls}


def roles(cls=MockPipelineAgent):
    return {r: cls(r, r.title(), "mock") for r in ("orchestrator", "researcher", "innovator", "validator")}


def test_fabricated_quote_is_dropped_before_ideas(tmp_path):
    async def fetch(url):
        return "A page that says something else entirely." if url.endswith("source-3") else await mock_page_fetcher(url)

    events = []
    pipe = Pipeline(roles(), Memory(str(tmp_path / "t.db")), emit=events.append, url_checker=ok, page_fetcher=fetch,
                    policy=Policy(max_attempts=1))
    res = run(pipe.run("Design the fault detection layer"))
    ids = [f["id"] for f in res["research"]["findings"]]
    assert "F3" not in ids and any(d["id"] == "F3" for d in res["research"]["dropped"])
    att = [e["data"] for e in events if e["kind"] == "attempt" and e["stage"] == "research"]
    assert att and att[0]["evidence"]["not_found"] >= 1


def test_verified_evidence_scores_higher_than_dead_evidence(tmp_path):
    async def none(url):
        return "Unrelated page text with no quotes from the mock researcher in it."

    def score(fetch):
        events = []
        pipe = Pipeline(roles(), Memory(str(tmp_path / f"{id(fetch)}.db")), emit=events.append, url_checker=ok, page_fetcher=fetch,
                        policy=Policy(max_attempts=1))
        try:
            run(pipe.run("Design the fault detection layer"))
        except Exception:  # noqa: BLE001 - everything fabricated may end the run; the attempt score is what we compare
            pass
        return next(e["data"]["score"] for e in events if e["kind"] == "attempt" and e["stage"] == "research")

    assert score(mock_page_fetcher) > score(none)


def test_brief_questions_are_sharded_across_researchers(tmp_path):
    calls = []

    class Four(MockPipelineAgent):
        def _p_brief(self, you, rnd, labels):
            b = super()._p_brief(you, rnd, labels)
            b["sub_questions"] = ["What exists?", "What limits?", "Which standards?", "Which datasets?"]
            return b

        async def _complete(self, system, user):
            if "TRIAD_STAGE=p_research" in user and "SHARD:" in user:
                calls.append(user)
            return await super()._complete(system, user)

    pipe = Pipeline(roles(Four), Memory(str(tmp_path / "t.db")), emit=lambda e: None, url_checker=ok, page_fetcher=mock_page_fetcher)
    res = run(pipe.run("Design the fault detection layer"))
    assert len(calls) == 2                                   # 4 questions -> 2 shards of 2
    assert "Q1" in calls[0] and "Q2" in calls[1] and res["research"]["findings"]
