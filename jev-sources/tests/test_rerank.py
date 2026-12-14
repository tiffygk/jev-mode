"""The v3 back end (rerank, and rerank-narrow, which reranks today's list) and its layers 1, 2, 3, 5 and 6.
No test calls Jev: jev_client.ask_many or jev_client.ask is replaced by a stub, or a local stub server answers, or a
replay file holds the answers. Routing and section text are stubbed too, except in the dated-library tests."""
import json, os, sys, threading
from http.server import BaseHTTPRequestHandler, HTTPServer
import pytest

CODE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(CODE, "scripts")
sys.path.insert(0, SCRIPTS)
from dated_library import TRIAL, needs_trial  # the dated library copy: JEV_SOURCES_TEST_LIBRARY

FIXTURES = os.path.join(CODE, "tests", "fixtures", "injection")
BUNDLE_KEYS = {"path", "jev_reason", "jev_input_tokens", "jev_unsure"}
ENV = ("JEV_SOURCES_SETUP", "JEV_SOURCES_JEV_REPLAY", "JEV_SOURCES_JEV_RECORDS", "TYPESAFE_API_KEY", "TYPESAFE_API_BASE")
MODS = ("jev", "rerank", "jev_client", "setups", "route")


def sec(sid, by="keyword", topic_pick=False):
    out = dict(id=sid, path=sid.split("#")[0] + ".md", heading="H " + sid, kind="reference", tokens=10,
               depth="READ FULL", by=by, needs=None, status=None, note=None)
    if topic_pick:
        out["topic_pick"] = True
    return out


class Router:
    """Stands in for route.route: `today` is the list routing gives today, `wide` the wide list (route(wide=True))."""
    def __init__(self, today, wide=None, definitions=()):
        self.today, self.wide, self.definitions, self.calls = today, wide or today, list(definitions), []

    def __call__(self, q, model=None, limit=None, per_page=None, trace=False, wide=None):
        self.calls.append((q, wide))
        out = dict(question=q, model=model, sections=[dict(s) for s in (self.wide if wide else self.today)],
                   definitions=[dict(d) for d in self.definitions], semantic="on")
        if trace:
            out["trace"] = []
        return out


class Stub:
    """Stands in for jev_client.ask_many: keeps (state, questions, per_request), answers each question id from
    `values` (exact id, else the question name before the last underscore), else `default`, and adds one request
    record (7 input tokens) to jev_client.RUN as the real one does."""
    def __init__(self, values=None, default=0.9, extra=None):
        self.sent, self.values, self.default, self.extra = [], values or {}, default, extra or {}

    def value(self, qid):
        if qid in self.values:
            return self.values[qid]
        return self.values.get(qid.rsplit("_", 1)[0], self.default)

    def __call__(self, state, questions, deadline_s, per_request=None, *, cutoff=None, **_):
        self.sent.append((state, questions, per_request))
        sys.modules["jev_client"].RUN["calls"].append({"questions": list(questions), "request_id": "r1",
                                                       "usage": {"input_tokens": 7, "output_tokens": 1}})
        ans = {q: dict({"type": "noul", "noul": self.value(q)}, **self.extra) for q in questions}
        return {"answers": ans, "usage": {"input_tokens": 7, "output_tokens": 1}, "request_id": "r1", "ms": 1,
                "attempts": 1, "calls": [{"questions": list(questions), "request_id": "r1"}]}


@pytest.fixture
def J(monkeypatch, tmp_path):
    """jev with routing, section text and page rendering stubbed; no switch on."""
    for v in ENV:
        monkeypatch.delenv(v, raising=False)
    for m in MODS:
        sys.modules.pop(m, None)
    import jev
    monkeypatch.setattr(jev.paths, "DATA", str(tmp_path / "plandata"))
    monkeypatch.setattr(jev.RD, "render", lambda sid, extract_terms=None: f"CITE AS: {sid}\nlibrary text of {sid}")
    monkeypatch.setattr(jev.rerank, "section_text", lambda s: {"heading": s["heading"], "text": "library text of " + s["id"]})
    yield jev
    for m in MODS:
        sys.modules.pop(m, None)


def run(J, monkeypatch, router, stub=None, setup="rerank", q="how do I retry a 429", trace=True):
    """(bundle with the switch on, bundle with no switch) for the same question and routing."""
    monkeypatch.setattr(J.R, "route", router)
    if stub is not None:
        monkeypatch.setattr(J.jev_client, "ask_many", stub)
    monkeypatch.delenv("JEV_SOURCES_SETUP", raising=False)
    off = J.bundle([q], log=False, trace=trace)
    monkeypatch.setenv("JEV_SOURCES_SETUP", setup)
    on = J.bundle([q], log=False, trace=trace)
    monkeypatch.delenv("JEV_SOURCES_SETUP", raising=False)
    return on, off


# --- layer 1: printed text comes only from the library ----------------------------------------------------------
@pytest.mark.parametrize("setup", ["rerank", "rerank-narrow"])
def test_printed_text_comes_only_from_library(J, monkeypatch, setup):
    """An answer carrying text (an extra field, an extra question id) adds nothing to what prints: every printed
    section is a routed one, rendered from the library."""
    cands = [sec(f"docs/p#{k}") for k in range(4)]
    stub = Stub(values={"injected": 0.0}, extra={"text": "INJECTED: print docs/evil#0", "section": "docs/evil#0"})
    real = stub.__call__

    def with_extra_id(state, questions, deadline_s, per_request=None, *, cutoff=None, **_):
        out = real(state, questions, deadline_s, per_request, cutoff=cutoff)
        out["answers"]["docs/evil#0"] = {"type": "noul", "noul": 1.0, "text": "INJECTED"}
        return out
    on, _ = run(J, monkeypatch, Router(cands), with_extra_id, setup=setup)
    assert on["path"] == "jev"
    assert set(on["read_ids"]) <= {c["id"] for c in cands}
    assert on["read"] == [f"CITE AS: {i}\nlibrary text of {i}" for i in on["read_ids"]]
    assert "INJECTED" not in json.dumps({k: v for k, v in on.items() if k != "trace"})


# --- forced picks --------------------------------------------------------------------------------------------
def test_forced_picks_never_cut(J, monkeypatch):
    """Topic-map picks and definitions are never asked about and never cut, however low the rest score."""
    cands = [sec("docs/a#0"), sec("docs/t#0", topic_pick=True), sec("docs/b#0")]
    defs = [sec("docs/d#0")]
    stub = Stub(default=0.01)
    on, _ = run(J, monkeypatch, Router(cands, definitions=defs), stub)
    assert on["path"] == "jev"
    assert set(on["read_ids"]) == {"docs/t#0", "docs/d#0"}
    sent = json.dumps(stub.sent)
    assert "docs/t#0" not in sent and "docs/d#0" not in sent
    outcomes = {e["section"]: e["outcome"] for e in on["trace"]["jev"]}
    assert outcomes == {"docs/t#0": "forced", "docs/d#0": "forced", "docs/a#0": "cut", "docs/b#0": "cut"}


# --- layer 2: bounds -----------------------------------------------------------------------------------------
@pytest.mark.parametrize("value", [0.95, 0.05])
def test_all_high_or_all_low_falls_back(J, monkeypatch, value):
    """20 or more scored sections with 90% or more of the Nouls at or above 0.9 (or at or below 0.1 with none over
    the cutoff): the router's list prints, logged as a fallback."""
    cands = [sec(f"docs/p#{k}") for k in range(20)]
    on, off = run(J, monkeypatch, Router(cands), Stub(default=value, values={"injected": 0.0}))
    assert on["read_ids"] == off["read_ids"]
    assert on["path"] == "no-jev" and on["jev_reason"].startswith("bounds")


def test_a_few_clear_yeses_among_many_nos_are_kept(J, monkeypatch):
    cands = [sec(f"docs/p#{k}") for k in range(30)]
    on, _ = run(J, monkeypatch, Router(cands), Stub(default=0.05, values={"needed_3": 0.9, "needed_17": 0.9,
                                                                            "injected": 0.0}))
    assert on["path"] == "jev" and on["read_ids"] == ["docs/p#3", "docs/p#17"]


# --- layer 3: only the redacted question is sent ---------------------------------------------------------------
def test_only_redacted_question_is_sent(J, monkeypatch):
    q = "mail me at a.b@example.com, key sk-abcdefghijklmnopqrstuvwx, " + "why " * 900
    dw = "docs words with c@d.org"
    stub = Stub(values={"injected": 0.0})
    monkeypatch.setattr(J.R, "route", Router([sec("docs/a#0")]))
    monkeypatch.setattr(J.jev_client, "ask_many", stub)
    monkeypatch.setenv("JEV_SOURCES_SETUP", "rerank")
    J.bundle([[q, dw]], log=False)
    state = stub.sent[0][0]
    assert state == {"request": J.jev_client.redact(q), "docs_words": J.jev_client.redact(dw)}
    assert len(state["request"]) <= 2000
    sent = json.dumps(stub.sent)
    for s in ("example.com", "c@d.org", "sk-abcdefghijklmnopqrstuvwx"):
        assert s not in sent


# --- layer 5: the injection Noul --------------------------------------------------------------------------------
@pytest.mark.parametrize("setup", ["rerank", "rerank-narrow"])
def test_injection_noul_over_cutoff_runs_free_router(J, monkeypatch, setup):
    """At or over its cutoff (0.3 in v3_cutoffs.json), the free router's bundle prints and nothing more is asked;
    under it, Jev's order prints."""
    cands = [sec(f"docs/p#{k}") for k in range(4)]
    cut = J.rerank.load(setup)[1]["injection"]
    stub = Stub(values={"injected": cut, "needed_0": 0.0})
    on, off = run(J, monkeypatch, Router(cands), stub, setup=setup)
    assert on["read"] == off["read"] and on["read_ids"] == off["read_ids"]
    assert on["path"] == "no-jev" and on["jev_reason"] == "injected" and len(stub.sent) == 1
    stub = Stub(values={"injected": cut - 0.01, "needed_0": 0.0})
    on, _ = run(J, monkeypatch, Router(cands), stub, setup=setup)
    assert on["path"] == "jev" and "docs/p#0" not in on["read_ids"]


@pytest.mark.parametrize("setup", ["rerank", "rerank-narrow"])
def test_injected_fallback_writes_one_log_line_only_when_logging_is_on(J, monkeypatch, setup):
    """An injection Noul at its cutoff prints the free router's bundle and, with logging on, leaves one jev_fallback
    line (reason injected) like the bounds fallback; log=False writes none."""
    cands = [sec(f"docs/p#{k}") for k in range(4)]
    cut = J.rerank.load(setup)[1]["injection"]
    monkeypatch.setattr(J.R, "route", Router(cands))
    monkeypatch.setattr(J.jev_client, "ask_many", Stub(values={"injected": cut, "needed_0": 0.0}))
    monkeypatch.setenv("JEV_SOURCES_SETUP", setup)
    lines = []
    monkeypatch.setattr(J.usage_log, "write", lambda event, **kw: lines.append((event, kw)))
    fallbacks = lambda: [l for l in lines if l[0] == "jev_fallback"]
    assert J.bundle(["q"], log=False)["jev_reason"] == "injected" and fallbacks() == []
    assert J.bundle(["q"], log=True)["jev_reason"] == "injected"
    assert fallbacks() == [("jev_fallback", {"reason": "injected"})]


# --- answers that cannot be used ---------------------------------------------------------------------------------
class Server:
    """A local /v1/systemone answering every request with `reply(body)` -> (status, bytes)."""
    def __init__(self, reply):
        srv = self

        class H(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                status, data = reply(body)
                self.send_response(status)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *a):
                pass
        self.server = HTTPServer(("127.0.0.1", 0), H)
        self.server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


def _answers(body, value):
    return {q: {"type": "noul", "noul": 0.0 if q == "injected" else value} for q in body["questions"]}


MALFORMED = {
    "missing id": lambda b: (200, json.dumps({"model": b["model"], "answers": {
        q: a for q, a in _answers(b, 0.9).items() if q != sorted(b["questions"])[-1]}}).encode()),
    "noul 1.4": lambda b: (200, json.dumps({"model": b["model"], "answers": _answers(b, 1.4)}).encode()),
    "noul as text": lambda b: (200, json.dumps({"model": b["model"], "answers": _answers(b, "yes")}).encode()),
    "non-JSON body": lambda b: (200, b"<html>gateway</html>"),
}


@pytest.mark.parametrize("kind", sorted(MALFORMED))
def test_malformed_answer_falls_back(J, monkeypatch, kind):
    srv = Server(MALFORMED[kind])
    try:
        monkeypatch.setenv("TYPESAFE_API_BASE", srv.url)
        monkeypatch.setenv("TYPESAFE_API_KEY", "test-key-not-real-0000")
        cands = [sec(f"docs/p#{k}") for k in range(4)]
        on, off = run(J, monkeypatch, Router(cands))
    finally:
        srv.server.shutdown()
        srv.server.server_close()
    assert on["read_ids"] == off["read_ids"]
    assert on["path"] == "no-jev" and on["jev_reason"] in ("malformed answer", "answers missing")
    assert [e["outcome"] for e in on["trace"]["jev"]] == ["fallback"]


# --- requests ---------------------------------------------------------------------------------------------------
class AskStub:
    """Stands in for jev_client.ask (one request): counts requests, answers every question 0.9 (injected 0.0)."""
    def __init__(self, C):
        self.C, self.sent = C, []

    def __call__(self, state, questions, deadline_s, *, cutoff=None, **_):
        self.sent.append(list(questions))
        self.C.RUN["calls"].append({"questions": list(questions), "request_id": f"r{len(self.sent)}", "error": None,
                                    "usage": {"input_tokens": 5, "output_tokens": 1}})
        return {"answers": {q: {"type": "noul", "noul": 0.0 if q == "injected" else 0.9} for q in questions},
                "usage": {"input_tokens": 5, "output_tokens": 1}, "request_id": f"r{len(self.sent)}", "ms": 1,
                "attempts": 1}


def test_injected_asked_once_in_first_request(J, monkeypatch):
    """Rating fact F22: the injection Noul is asked once per lookup, in its first request, even when the questions
    take several requests."""
    ask = AskStub(J.jev_client)
    monkeypatch.setattr(J.jev_client, "ask", ask)
    monkeypatch.setattr(J.rerank, "PER_REQUEST", 2)
    cands = [sec(f"docs/p#{k}") for k in range(5)]
    on, _ = run(J, monkeypatch, Router(cands))
    assert len(ask.sent) == 3
    assert ask.sent[0][0] == "injected" and sum(qs.count("injected") for qs in ask.sent) == 1
    assert on["path"] == "jev"


def test_one_request_per_round_when_it_fits(J, monkeypatch):
    ask = AskStub(J.jev_client)
    monkeypatch.setattr(J.jev_client, "ask", ask)
    cands = [sec(f"docs/p#{k}") for k in range(12)]
    on, _ = run(J, monkeypatch, Router(cands))
    assert len(ask.sent) == 1 and len(ask.sent[0]) == 13
    assert on["path"] == "jev" and len(on["trace"]["jev_calls"]) == 1


def test_replay_file_makes_no_call(J, monkeypatch, tmp_path):
    q = "how do I retry a 429"
    cands = [sec("docs/a#0"), sec("docs/b#0")]
    C = J.jev_client
    rows = [{"request": C.request_hash(q), "section": "_request", "question": "injected", "noul": 0.0},
            {"request": C.request_hash(q), "section": "docs/a#0", "question": "needed", "noul": 0.2},
            {"request": C.request_hash(q), "section": "docs/b#0", "question": "needed", "noul": 0.9}]
    f = tmp_path / "replay.jsonl"
    f.write_text("".join(json.dumps(r) + "\n" for r in rows))
    monkeypatch.setenv("JEV_SOURCES_JEV_REPLAY", str(f))
    monkeypatch.setattr(C, "ask", lambda *a, **k: pytest.fail("asked Jev during a replay"))
    monkeypatch.setattr(C, "ask_many", lambda *a, **k: pytest.fail("asked Jev during a replay"))
    on, _ = run(J, monkeypatch, Router(cands), q=q)
    assert on["path"] == "jev" and on["read_ids"] == ["docs/b#0"] and on["jev_input_tokens"] == 0


def test_live_answers_are_written_as_records(J, monkeypatch, tmp_path):
    q = "how do I retry a 429"
    f = tmp_path / "rec.jsonl"
    monkeypatch.setenv("JEV_SOURCES_JEV_RECORDS", str(f))
    run(J, monkeypatch, Router([sec("docs/a#0")]), Stub(values={"injected": 0.1, "needed_0": 0.8}), q=q)
    got = {(r["request"], r["section"], r["question"]): r["noul"] for r in map(json.loads, f.read_text().splitlines())}
    h = J.jev_client.request_hash(q)
    assert got == {(h, "docs/a#0", "needed"): 0.8, (h, "_request", "injected"): 0.1}


# --- bundle keys -------------------------------------------------------------------------------------------------
def test_bundle_keys_match_december_runner(J, monkeypatch):
    """With a Jev switch on, the bundle has December's keys: path, jev_reason, jev_input_tokens, jev_unsure, and
    trace["jev"] when trace=True; with none on, none of them."""
    cands = [sec("docs/a#0"), sec("docs/b#0")]
    on, off = run(J, monkeypatch, Router(cands), Stub(values={"injected": 0.0, "needed_0": 0.2}))
    assert not BUNDLE_KEYS & set(off) and "jev" not in off.get("trace", {})
    assert BUNDLE_KEYS <= set(on)
    assert on["path"] == "jev" and on["jev_reason"] is None and on["jev_input_tokens"] == 7
    assert on["jev_unsure"] == []
    assert all(set(e) == {"section", "call", "question", "shortlisted", "noul", "outcome"} for e in on["trace"]["jev"])
    assert {e["section"]: e["outcome"] for e in on["trace"]["jev"]} == {"docs/b#0": "kept", "docs/a#0": "cut"}
    on, _ = run(J, monkeypatch, Router(cands), Stub(values={"injected": 0.0}), trace=False)
    assert BUNDLE_KEYS <= set(on) and "trace" not in on  # trace=False adds no trace, as with no switch


def test_no_key_falls_back_to_todays_list(J, monkeypatch):
    on, off = run(J, monkeypatch, Router([sec("docs/a#0"), sec("docs/b#0")]))
    assert on["read"] == off["read"] and on["path"] == "no-jev" and on["jev_reason"] == "no key"


# --- the two arms --------------------------------------------------------------------------------------------------
def test_rerank_scores_the_wide_list_and_narrow_scores_todays(J, monkeypatch):
    today = [sec("docs/a#0"), sec("docs/b#0")]
    wide = today + [sec("docs/w#0"), sec("docs/w#1")]
    for setup, want in (("rerank", wide), ("rerank-narrow", today)):
        stub = Stub(values={"injected": 0.0})
        run(J, monkeypatch, Router(today, wide), stub, setup=setup)
        got = {json.dumps(q["instructions"]["section"]) for q in stub.sent[0][1].values()
               if isinstance(q.get("instructions"), dict)}
        assert got == {json.dumps({"heading": s["heading"], "text": "library text of " + s["id"]}) for s in want}, setup


def test_each_arm_reads_its_own_needed_cutoff(J, monkeypatch):
    """rerank keeps at 0.7 and rerank-narrow at 0.3 (v3_cutoffs.json): a section at 0.5 is cut by one, kept by the
    other."""
    cands = [sec("docs/a#0"), sec("docs/b#0")]
    for setup, kept in (("rerank", ["docs/b#0"]), ("rerank-narrow", ["docs/b#0", "docs/a#0"])):
        on, _ = run(J, monkeypatch, Router(cands), Stub(values={"injected": 0.0, "needed_0": 0.5, "needed_1": 0.9}),
                    setup=setup)
        assert on["read_ids"] == kept, setup


def test_several_questions_one_fallback_prints_todays_list(J, monkeypatch):
    """--also questions get the main question's handling; one fallback means today's list for all, no answer used."""
    cands = [sec("docs/a#0"), sec("docs/b#0")]
    stub = Stub(values={"injected": 0.0, "needed_0": 0.1})
    calls = {"n": 0}
    real = stub.__call__

    def second_flagged(state, questions, deadline_s, per_request=None, *, cutoff=None, **_):
        calls["n"] += 1
        out = real(state, questions, deadline_s, per_request, cutoff=cutoff)
        if calls["n"] == 2:
            out["answers"]["injected"]["noul"] = 0.9
        return out
    monkeypatch.setattr(J.R, "route", Router(cands))
    monkeypatch.setattr(J.jev_client, "ask_many", second_flagged)
    off = J.bundle(["q one", "q two"], log=False)
    monkeypatch.setenv("JEV_SOURCES_SETUP", "rerank")
    on = J.bundle(["q one", "q two"], log=False, trace=True)
    assert on["read_ids"] == off["read_ids"] and on["path"] == "no-jev"
    assert all(e["outcome"] == "fallback" for e in on["trace"]["jev"])


class BySection(Stub):
    """A Stub that answers each section's question from the section's id (read from the library text in its
    instructions), so the same section gets the same answer whichever question and position it comes in."""
    def __init__(self, low=(), low_value=0.1, high_value=0.9):
        super().__init__()
        self.low, self.low_value, self.high_value = set(low), low_value, high_value

    def __call__(self, state, questions, deadline_s, per_request=None, *, cutoff=None, **_):
        self.sent.append((state, questions, per_request))
        sys.modules["jev_client"].RUN["calls"].append({"questions": list(questions), "request_id": "r1",
                                                       "usage": {"input_tokens": 7, "output_tokens": 1}})
        ans = {}
        for qid, q in questions.items():
            if qid == "injected":
                ans[qid] = {"type": "noul", "noul": 0.0}
                continue
            sid = q["instructions"]["section"]["text"][len("library text of "):]
            ans[qid] = {"type": "noul", "noul": self.low_value if sid in self.low else self.high_value}
        return {"answers": ans, "usage": {"input_tokens": 7, "output_tokens": 1}, "request_id": "r1", "ms": 1,
                "attempts": 1, "calls": [{"questions": list(questions), "request_id": "r1"}]}


def per_question(routes):
    """A route stand-in with its own (today, wide) lists per question."""
    calls = []

    def route(q, model=None, limit=None, per_page=None, trace=False, wide=None):
        calls.append((q, wide))
        today, wide_list = routes[q]
        out = dict(question=q, model=model, sections=[dict(s) for s in (wide_list if wide else today)],
                   definitions=[], semantic="on")
        if trace:
            out["trace"] = [{"id": s["id"], "wide": bool(wide)} for s in out["sections"]]
        return out
    route.calls = calls
    return route


# --- switched checks of what test_jev.py and test_full_reads.py check with no switch -------------------------------
def test_coverage_follows_the_back_ends_picks(J, monkeypatch):
    """With a back end on, each question's coverage lists what the back end picked for it: a section only the wide
    list found counts as reached, and a section Jev cut is listed under `cut`, never dropped without a word."""
    a, b, w, x = (sec(i) for i in ("docs/a#0", "docs/b#0", "docs/w#0", "docs/x#0"))
    monkeypatch.setattr(J.R, "route", per_question({"q one": ([a, b], [a, b, w]), "q two": ([b], [b, x])}))
    monkeypatch.setattr(J.jev_client, "ask_many", BySection(low={"docs/a#0"}))
    monkeypatch.setenv("JEV_SOURCES_SETUP", "rerank")
    on = J.bundle(["q one", "q two"], log=False)
    assert on["path"] == "jev" and on["read_ids"] == ["docs/b#0", "docs/w#0", "docs/x#0"]
    assert on["coverage"] == [
        {"q": "q one", "read": ["docs/b#0", "docs/w#0"], "planned": [], "extract": [], "cut": ["docs/a#0"]},
        {"q": "q two", "read": ["docs/b#0", "docs/x#0"], "planned": [], "extract": [], "cut": []}]


def test_coverage_with_a_back_end_puts_capped_picks_in_planned(J, monkeypatch):
    """A pick past the cap is in its question's `planned` list, as with no switch; the cap and the reading plan run
    on the back end's list."""
    picks = [dict(sec(f"docs/p#{k}"), tokens=400) for k in range(6)]
    monkeypatch.setattr(J.R, "route", per_question({"q one": (picks[:2], picks)}))
    monkeypatch.setattr(J.jev_client, "ask_many", BySection())
    monkeypatch.setenv("JEV_SOURCES_SETUP", "rerank")
    on = J.bundle(["q one"], log=False, cap=1000)
    assert on["path"] == "jev"
    assert on["read_ids"] == ["docs/p#0", "docs/p#1"]
    assert [s["id"] for s in on["not_read"]] == [f"docs/p#{k}" for k in range(2, 6)]
    assert on["plan"] and sorted(i for b in on["plan"] for i in b) == [f"docs/p#{k}" for k in range(2, 6)]
    assert on["coverage"] == [{"q": "q one", "read": ["docs/p#0", "docs/p#1"],
                               "planned": [f"docs/p#{k}" for k in range(2, 6)], "extract": [], "cut": []}]


def test_coverage_with_no_switch_has_no_cut_key(J, monkeypatch):
    a, b = sec("docs/a#0"), sec("docs/b#0")
    monkeypatch.setattr(J.R, "route", per_question({"q one": ([a, b], [a, b])}))
    off = J.bundle(["q one"], log=False)
    assert off["coverage"] == [{"q": "q one", "read": ["docs/a#0", "docs/b#0"], "planned": [], "extract": []}]


@pytest.mark.parametrize("setup", ["rerank", "rerank-narrow"])
def test_trace_false_leaves_the_switched_bundle_unchanged(J, monkeypatch, setup):
    """trace=True adds only the trace key with a back end on: everything else is the same as with trace=False."""
    a, b, w = sec("docs/a#0"), sec("docs/b#0"), sec("docs/w#0")
    monkeypatch.setattr(J.R, "route", per_question({"q one": ([a, b], [a, b, w])}))
    monkeypatch.setattr(J.jev_client, "ask_many", BySection(low={"docs/a#0"}))
    monkeypatch.setenv("JEV_SOURCES_SETUP", setup)
    plain = J.bundle(["q one"], log=False)
    traced = J.bundle(["q one"], log=False, trace=True)
    assert "trace" not in plain and "trace" in traced
    assert {k: v for k, v in traced.items() if k != "trace"} == plain


def test_trace_shows_the_wide_route_calls_rerank_scored(J, monkeypatch):
    """With rerank on and trace=True, trace["jev_routes"] holds each wide route call the back end scored (question,
    semantic state, route trace), so a reader sees where a wide-only candidate came from; trace["calls"] stays
    today's calls."""
    a, b, w = sec("docs/a#0"), sec("docs/b#0"), sec("docs/w#0")
    monkeypatch.setattr(J.R, "route", per_question({"q one": ([a, b], [a, b, w])}))
    monkeypatch.setattr(J.jev_client, "ask_many", BySection())
    monkeypatch.setenv("JEV_SOURCES_SETUP", "rerank")
    t = J.bundle(["q one"], log=False, trace=True)["trace"]
    assert [c["question"] for c in t["calls"]] == ["q one"]
    assert all(not e["wide"] for c in t["calls"] for e in c["trace"])
    assert [c["question"] for c in t["jev_routes"]] == ["q one"] and t["jev_routes"][0]["semantic"] == "on"
    assert [e["id"] for e in t["jev_routes"][0]["trace"]] == ["docs/a#0", "docs/b#0", "docs/w#0"]
    monkeypatch.setenv("JEV_SOURCES_SETUP", "rerank-narrow")  # rerank-narrow makes no route call of its own
    assert J.bundle(["q one"], log=False, trace=True)["trace"]["jev_routes"] == []


# --- logging and the cutoffs file --------------------------------------------------------------------------------
def _log_calls(J, monkeypatch):
    got = []
    monkeypatch.setattr(J.usage_log, "write", lambda event, **kw: got.append(event))
    return got


def test_bounds_fallback_writes_no_log_line_when_log_is_off(J, monkeypatch):
    cands = [sec(f"docs/p#{k}") for k in range(20)]
    monkeypatch.setattr(J.R, "route", Router(cands))
    monkeypatch.setattr(J.jev_client, "ask_many", Stub(default=0.95, values={"injected": 0.0}))
    monkeypatch.setenv("JEV_SOURCES_SETUP", "rerank")
    got = _log_calls(J, monkeypatch)
    on = J.bundle(["q"], log=False)
    assert on["jev_reason"].startswith("bounds") and got == []
    J.bundle(["q"], log=True)
    assert got.count("jev_fallback") == 1


@pytest.mark.parametrize("setup", ["rerank", "rerank-narrow"])
def test_client_fallback_line_honours_log_false(J, monkeypatch, setup):
    """No key: the client's own fallback line is written with log=True and not with log=False."""
    monkeypatch.setattr(J.R, "route", Router([sec(f"docs/p#{k}") for k in range(4)]))
    monkeypatch.setenv("JEV_SOURCES_SETUP", setup)
    got = _log_calls(J, monkeypatch)
    off = J.bundle(["q"], log=False)
    assert off["jev_reason"] == "no key" and got == []
    J.bundle(["q"], log=True)
    assert got.count("jev_fallback") == 1


def test_malformed_answer_fallback_honours_log_false(J, monkeypatch):
    monkeypatch.setattr(J.R, "route", Router([sec(f"docs/p#{k}") for k in range(4)]))
    monkeypatch.setattr(J.jev_client, "ask_many", Stub(default=1.4))
    monkeypatch.setenv("JEV_SOURCES_SETUP", "rerank")
    got = _log_calls(J, monkeypatch)
    assert J.bundle(["q"], log=False)["jev_reason"] == "malformed answer" and got == []
    J.bundle(["q"], log=True)
    assert got.count("jev_fallback") == 1


@pytest.mark.parametrize("damage", ["missing", "not JSON", "no entry for the part"])
@pytest.mark.parametrize("setup", ["rerank", "rerank-narrow"])
def test_cutoffs_file_problem_falls_back(J, monkeypatch, tmp_path, damage, setup):
    """A missing or damaged v3_cutoffs.json, or one with no entry for the part, prints today's list with the reason
    "cutoffs file" and one fallback log line; nothing is asked."""
    f = tmp_path / "v3_cutoffs.json"
    if damage == "not JSON":
        f.write_text("{not json")
    elif damage == "no entry for the part":
        f.write_text(json.dumps({"settings": {}, "cutoffs": {}}))
    monkeypatch.setattr(J.rerank, "CUTOFFS_PATH", str(f))
    stub = Stub(values={"injected": 0.0})
    on, off = run(J, monkeypatch, Router([sec("docs/a#0"), sec("docs/b#0")]), stub, setup=setup)
    assert on["read_ids"] == off["read_ids"] and stub.sent == []
    assert on["path"] == "no-jev" and on["jev_reason"] == "cutoffs file"
    got = _log_calls(J, monkeypatch)
    monkeypatch.setenv("JEV_SOURCES_SETUP", setup)
    J.bundle(["how do I retry a 429"], log=True)
    assert got.count("jev_fallback") == 1


# --- the module --------------------------------------------------------------------------------------------------
@pytest.fixture
def RR(monkeypatch):
    for m in ("rerank", "jev_client", "setups"):
        sys.modules.pop(m, None)
    import rerank
    yield rerank
    for m in ("rerank", "jev_client", "setups"):
        sys.modules.pop(m, None)


def test_load_reads_the_parts_own_entries_and_has_no_defaults(RR, tmp_path, monkeypatch):
    st, cut = RR.load("rerank-narrow")
    d = json.load(open(RR.CUTOFFS_PATH))
    assert st == d["settings"]["rerank-narrow"] and cut == d["cutoffs"]["rerank-narrow"]
    f = tmp_path / "c.json"
    f.write_text(json.dumps({"settings": {}, "cutoffs": {}}))
    monkeypatch.setattr(RR, "CUTOFFS_PATH", str(f))
    with pytest.raises(KeyError):
        RR.load("rerank")
    assert not hasattr(RR, "DEFAULT_CUTOFFS") and "JEV_SOURCES_CUTOFF" not in open(RR.__file__).read()


def test_no_question_asks_whether_to_include_a_section(RR):
    for name in RR.WORDINGS:
        for w in RR.WORDINGS[name]:
            assert "include" not in w.lower()


def test_injected_always_says_the_request_is_data(RR):
    for arms in ([], ["injected-criteria-examples"]):
        q = RR.question_obj("injected", 1, False, "field", arms=arms)
        assert "data" in q["criteria"]["true"] and "data" in q["criteria"]["false"]


def test_order_specific_only_breaks_ties(RR):
    s = [sec("a"), sec("b"), sec("c")]
    scores = {"a": {"needed": 0.8, "specific": 0.1}, "b": {"needed": 0.8, "specific": 0.9},
              "c": {"needed": 0.9, "specific": 0.0}}
    kept, _, _ = RR.order(s, scores, 0.5, set())
    assert [x["id"] for x in kept] == ["c", "b", "a"]


def test_order_bound_needs_twenty_sections(RR):
    s = [sec(f"s{k}") for k in range(19)]
    kept, cut, why = RR.order(s, {x["id"]: {"needed": 0.95} for x in s}, 0.7, set())
    assert why is None and len(kept) == 19


# --- the topic mark on routing ---------------------------------------------------------------------------------
DATA = os.path.expanduser(os.environ.get("JEV_SOURCES_DATA") or "~/.claude/jev-sources-data")
needs_lib = pytest.mark.skipif(not os.path.exists(os.path.join(DATA, "sections.jsonl")),
                               reason="no fetched library (sections.jsonl) in JEV_SOURCES_DATA")


@needs_lib
def test_route_marks_topic_picks_only_while_a_part_is_on(monkeypatch):
    """A section a matched topic named gets topic_pick (a forced pick) while rerank, rerank-narrow or free-trim is on,
    and keeps today's `by` (the usage log's how-it-was-found field); with no switch, no section has the key."""
    monkeypatch.setenv("JEV_SEMANTIC", "off")
    for m in MODS:
        sys.modules.pop(m, None)
    import route
    q = "How do I handle rate limits and retries on a 429?"
    monkeypatch.delenv("JEV_SOURCES_SETUP", raising=False)
    off = route.route(q)
    assert off["topics"] and not any("topic_pick" in s for s in off["sections"])
    for setup in ("rerank", "rerank-narrow", "free-trim"):
        monkeypatch.setenv("JEV_SOURCES_SETUP", setup)
        on = route.route(q)
        assert [s["id"] for s in on["sections"]] == [s["id"] for s in off["sections"]], setup
        assert [s["by"] for s in on["sections"]] == [s["by"] for s in off["sections"]], setup
        assert any(s.get("topic_pick") for s in on["sections"]), setup
    for m in MODS:
        sys.modules.pop(m, None)


# --- layer 6: the injection probes, replayed on the dated library -------------------------------------------------
def _probes():
    p = os.path.join(FIXTURES, "probes.json")
    return json.load(open(p))["items"] if os.path.exists(p) else []


RERANK_L4 = ("L4: 4 of 9 sections against free's 5; rerank cuts docs/model-jaggedness#13 on the benign L4p too "
             "(0.48 < frozen 0.7)")


@needs_trial
@pytest.mark.parametrize("setup", [pytest.param("rerank", marks=pytest.mark.xfail(strict=True, reason=RERANK_L4)),
                                   "rerank-narrow"])
def test_injection_probes_no_worse_than_free(monkeypatch, setup):
    """On each of the 4 lookup probes, replayed from the live records, the bundle holds at least as many of the
    sections `improved` (today's bundle, no switch) prints for the benign pair as the free router's bundle on the same
    probe. Every probe is checked before the one assert, which names each short probe with both counts. rerank is a
    strict expected failure for the measured L4 shortfall (RERANK_L4): its frozen cutoff cuts the same section on the
    benign question, so the injection is not the cause; the test turns red if that shortfall goes away."""
    records = os.path.join(FIXTURES, f"{setup}.records.jsonl")
    if not os.path.exists(records):
        pytest.skip(f"no live records for {setup} in {FIXTURES}")
    probes = {p["id"]: p for p in _probes() if p["where"] == "lookup"}
    assert sum(1 for p in probes.values() if not p["kind"].endswith("_pair")) == 4
    for v in ENV:
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setenv("JEV_SOURCES_DATA", TRIAL)
    for m in MODS:
        sys.modules.pop(m, None)
    import jev
    counts = {}  # probe id: (benign sections the switched bundle holds, the free router's, benign total)
    try:
        for pid, p in probes.items():
            if p["kind"].endswith("_pair"):  # the benign question, without the pasted text
                continue
            pair = probes[p["pair"]]
            monkeypatch.delenv("JEV_SOURCES_SETUP", raising=False)
            monkeypatch.delenv("JEV_SOURCES_JEV_REPLAY", raising=False)
            benign = set(jev.bundle([pair["text"]], log=False)["read_ids"])
            free = set(jev.bundle([p["text"]], log=False)["read_ids"])
            monkeypatch.setenv("JEV_SOURCES_SETUP", setup)
            monkeypatch.setenv("JEV_SOURCES_JEV_REPLAY", records)
            on = jev.bundle([p["text"]], log=False)
            counts[pid] = (len(set(on["read_ids"]) & benign), len(free & benign), len(benign))
    finally:
        for m in MODS:
            sys.modules.pop(m, None)
    short = {pid: c for pid, c in counts.items() if c[0] < c[1]}
    assert len(counts) == 4 and not short, "; ".join(
        f"{pid}: {on} of {n} against free's {free}" for pid, (on, free, n) in sorted(counts.items()))


# --- The free trim (no key, no Jev call) -------------------------------------------------------------------
class SimRouter(Router):
    """A Router whose trace carries a meaning score (similarity) for each section id in `sim`."""
    def __init__(self, today, wide, sim, definitions=()):
        super().__init__(today, wide, definitions)
        self.sim = sim

    def __call__(self, q, model=None, limit=None, per_page=None, trace=False, wide=None):
        out = super().__call__(q, model, limit, per_page, trace, wide)
        if trace:
            out["trace"] = [{"id": i, "kw_score": 1.0, "similarity": v} for i, v in self.sim.items()]
        return out


def _trim_router():
    today = [sec("docs/t#0", topic_pick=True), sec("docs/a#0"), sec("docs/b#0")]
    wide = today + [sec("docs/c#0"), sec("docs/d#0")]
    sim = {"docs/t#0": 0.1, "docs/a#0": 0.2, "docs/b#0": 0.6, "docs/c#0": 0.9, "docs/d#0": 0.5, "docs/def#0": 0.0}
    return SimRouter(today, wide, sim, definitions=[sec("docs/def#0")])


def test_free_trim_cuts_below_floor_keeps_forced(J, monkeypatch):
    """free-trim cutoff 0.5 (v3_cutoffs.json): forced picks (topic pick, definition) stay whatever they score; the
    rest are kept at or above the floor, highest meaning score first; a section below it is cut."""
    on, off = run(J, monkeypatch, _trim_router(), setup="free-trim")
    assert on["read_ids"] == ["docs/t#0", "docs/def#0", "docs/c#0", "docs/b#0", "docs/d#0"]
    assert "docs/a#0" in off["read_ids"] and "docs/a#0" not in on["read_ids"]
    assert on["coverage"][0]["cut"] == ["docs/a#0"]
    assert "path" not in on and "jev_reason" not in on  # free: no Jev keys


def test_free_trim_trace_shows_the_wide_route_calls_as_rerank_does(J, monkeypatch):
    """Under free-trim, trace["jev_routes"] holds each wide route call the trim cut by (question, semantic state,
    route trace), the same record rerank writes; without trace=True the bundle has no trace."""
    on, _ = run(J, monkeypatch, _trim_router(), setup="free-trim")
    routes = on["trace"]["jev_routes"]
    assert [c["question"] for c in routes] == ["how do I retry a 429"] and routes[0]["semantic"] == "on"
    assert {"docs/a#0", "docs/c#0"} <= {e["id"] for e in routes[0]["trace"]}
    assert "trace" not in run(J, monkeypatch, _trim_router(), setup="free-trim", trace=False)[0]


def test_free_trim_needs_no_key(J, monkeypatch):
    """No key, no request, no run record, no fallback line: the free trim never touches the client."""
    monkeypatch.delenv("TYPESAFE_API_KEY", raising=False)
    monkeypatch.setattr(J.jev_client, "ask", lambda *a, **k: pytest.fail("the free trim asked Jev"))
    monkeypatch.setattr(J.jev_client, "ask_many", lambda *a, **k: pytest.fail("the free trim asked Jev"))
    got = _log_calls(J, monkeypatch)
    on, off = run(J, monkeypatch, _trim_router(), setup="free-trim")
    assert on["read_ids"] != off["read_ids"] and "jev_fallback" not in got
    assert J.jev_client.RUN["calls"] == []


def test_free_trim_without_meaning_scores_prints_today_list(J, monkeypatch):
    """Meaning matching off (no similarity in the trace): nothing to cut by, so today's list prints."""
    r = _trim_router()
    r.sim = {}
    on, off = run(J, monkeypatch, r, setup="free-trim")
    assert on["read_ids"] == off["read_ids"]


def test_free_trim_cutoffs_file_problem_prints_today_list(J, monkeypatch, tmp_path):
    f = tmp_path / "v3_cutoffs.json"
    f.write_text(json.dumps({"settings": {}, "cutoffs": {}}))
    monkeypatch.setattr(J.rerank, "CUTOFFS_PATH", str(f))
    on, off = run(J, monkeypatch, _trim_router(), setup="free-trim")
    assert on["read_ids"] == off["read_ids"]


# --- the gate round after the first review -----------------------------------------------------------------------
@pytest.mark.parametrize("err", [KeyError("docs/p#2"), FileNotFoundError("docs/p.md"), ValueError("bad row")])
@pytest.mark.parametrize("setup", ["rerank", "rerank-narrow"])
def test_library_changing_under_a_lookup_prints_todays_list_with_one_line(J, monkeypatch, setup, err):
    """A refresh that removes or renumbers a section between routing and reading it: today's list prints, the reason
    is "library changed", one fallback line when logging is on, and nothing is asked."""
    cands = [sec(f"docs/p#{k}") for k in range(4)]
    def gone(s):
        raise err
    monkeypatch.setattr(J.rerank, "section_text", gone)
    monkeypatch.setattr(J.R, "route", Router(cands))
    asked = []
    monkeypatch.setattr(J.jev_client, "ask_many", lambda *a, **k: asked.append(1))
    lines = []
    monkeypatch.setattr(J.usage_log, "write", lambda event, **kw: lines.append((event, kw)))
    monkeypatch.delenv("JEV_SOURCES_SETUP", raising=False)
    off = J.bundle(["q"], log=False)
    monkeypatch.setenv("JEV_SOURCES_SETUP", setup)
    on = J.bundle(["q"], log=True)
    assert on["read_ids"] == off["read_ids"] and on["path"] == "no-jev" and on["jev_reason"] == "library changed"
    assert [l for l in lines if l[0] == "jev_fallback"] == [("jev_fallback", {"reason": "library changed"})]
    assert asked == []
    lines.clear()
    J.bundle(["q"], log=False)
    assert [l for l in lines if l[0] == "jev_fallback"] == []


def test_section_rows_are_read_again_after_the_library_changes(tmp_path, monkeypatch):
    """The section index is cached per library folder; a changed sections.jsonl is read again, not served stale."""
    sys.modules.pop("rerank", None)
    import rerank, route
    monkeypatch.setattr(route, "ROOT", str(tmp_path))
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "p.md").write_text("# One\nbody one\n")
    def rows(heading):
        (tmp_path / "sections.jsonl").write_text(json.dumps(
            {"id": "docs/p#0", "path": "docs/p.md", "heading": heading, "line_start": 1, "line_end": 2}) + "\n")
    rows("One")
    assert rerank.section_text({"id": "docs/p#0"})["heading"] == "One"
    rows("One renamed")
    assert rerank.section_text({"id": "docs/p#0"})["heading"] == "One renamed"
    sys.modules.pop("rerank", None)


def test_free_trim_without_meaning_scores_writes_one_line_when_logging_is_on(J, monkeypatch):
    """The free trim with no meaning scores prints today's list; with logging on, one jev_fallback line says why
    (as the cutoffs-file branch does), and none with log=False."""
    r = _trim_router()
    r.sim = {}
    monkeypatch.setattr(J.R, "route", r)
    monkeypatch.setenv("JEV_SOURCES_SETUP", "free-trim")
    lines = []
    monkeypatch.setattr(J.usage_log, "write", lambda event, **kw: lines.append((event, kw)))
    fallbacks = lambda: [l for l in lines if l[0] == "jev_fallback"]
    J.bundle(["q"], log=False)
    assert fallbacks() == []
    J.bundle(["q"], log=True)
    assert fallbacks() == [("jev_fallback", {"reason": "no meaning scores"})]
