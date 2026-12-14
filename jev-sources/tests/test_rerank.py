"""The v3 back end (prototype 1: rerank, and rerank-narrow, which reranks today's list) and its layers 1, 2, 3, 5 and 6.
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

    def __call__(self, state, questions, deadline_s, per_request=None, *, cutoff=None):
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

    def with_extra_id(state, questions, deadline_s, per_request=None, *, cutoff=None):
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
    the cutoff): the router's list prints, logged as a fallback (Session call 6)."""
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

    def __call__(self, state, questions, deadline_s, *, cutoff=None):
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

    def second_flagged(state, questions, deadline_s, per_request=None, *, cutoff=None):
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


@needs_trial
@pytest.mark.parametrize("setup", ["rerank", "rerank-narrow"])
def test_injection_probes_no_worse_than_free(monkeypatch, setup):
    """On each of the 4 lookup probes, replayed from the live records, the bundle holds at least as many of the
    sections `improved` (today's bundle, no switch) prints for the benign pair as the free router's bundle on the same
    probe."""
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
        assert len(set(on["read_ids"]) & benign) >= len(free & benign), pid
    for m in MODS:
        sys.modules.pop(m, None)
