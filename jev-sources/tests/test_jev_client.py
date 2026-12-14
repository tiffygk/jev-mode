"""jev_client.py: the one Jev caller. Every test talks to a local stub through TYPESAFE_API_BASE; none calls Jev."""
import hashlib, json, os, socket, sys, threading, time, types
from http.server import BaseHTTPRequestHandler, HTTPServer
import pytest

CODE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(CODE, "scripts")
sys.path.insert(0, SCRIPTS)
FAKE_KEY = "test-key-not-real-0000"


class Stub:
    """A scripted /v1/systemone: each request takes the next (status, headers, body) from `script`; when the script
    runs out, it answers every question with noul 0.5, or keeps sending `always` when that is set. A body given as
    bytes is sent as it is (not JSON-encoded); `trickle` = (seconds, bytes) sends the body that many bytes at a time
    with that wait after each piece; `short` = n announces n bytes more than it sends, then closes. Each request's headers and body are kept in `seen`."""
    def __init__(self):
        self.script, self.seen, self.delay, self.always, self.trickle = [], [], 0.0, None, None
        self.short = 0  # bytes the Content-Length announces beyond what is sent: a reply cut short
        stub = self

        class H(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                stub.seen.append({"path": self.path, "headers": dict(self.headers), "body": body})
                if stub.delay:
                    time.sleep(stub.delay)
                if stub.script:
                    status, headers, out = stub.script.pop(0)
                elif stub.always:
                    status, headers, out = stub.always
                else:
                    status, headers = 200, {}
                    out = {"model": body["model"], "answers": {q: {"type": "noul", "noul": 0.5} for q in body["questions"]},
                           "usage": {"input_tokens": 10, "output_tokens": 1}}
                data = out if isinstance(out, bytes) else json.dumps(out).encode()  # bytes go out as they are
                try:
                    self.send_response(status)
                    for k, v in headers.items():
                        self.send_header(k, v)
                    self.send_header("Content-Length", str(len(data) + stub.short))
                    self.end_headers()
                    if stub.trickle:  # (seconds, bytes): one small piece of the body at a time
                        wait, size = stub.trickle
                        for i in range(0, len(data), size):
                            self.wfile.write(data[i:i + size]); self.wfile.flush(); time.sleep(wait)
                    else:
                        self.wfile.write(data)
                except OSError:  # the client gave up first
                    pass

            def log_message(self, *a):
                pass

        self.server = HTTPServer(("127.0.0.1", 0), H)
        self.server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


@pytest.fixture
def stub(monkeypatch):
    s = Stub()
    monkeypatch.setenv("TYPESAFE_API_BASE", s.url)
    monkeypatch.setenv("TYPESAFE_API_KEY", FAKE_KEY)
    yield s
    s.server.shutdown()
    s.server.server_close()


@pytest.fixture
def C(monkeypatch):
    for v in ("JEV_SOURCES_JEV_REPLAY", "JEV_SOURCES_JEV_RECORDS", "JEV_SOURCES_SETUP"):
        monkeypatch.delenv(v, raising=False)
    sys.modules.pop("jev_client", None)
    import jev_client
    jev_client.SLEEP = lambda s: None  # backoff waits are counted, not slept
    yield jev_client
    sys.modules.pop("jev_client", None)


Q = {"needed": {"type": "noul", "instructions": "Does the section answer the question?"}}


def _ok(noul=0.9, model="jev-1.14.0", rid="req_1"):
    return (200, {"request-id": rid} if rid else {}, {"model": model, "answers": {"needed": {"type": "noul", "noul": noul}},
                                                      "usage": {"input_tokens": 40, "output_tokens": 2}})


# --- the request ---------------------------------------------------------------------------------------------
def test_pins_jev_1_14_0(C, stub):
    """docs/models.md#Current models: model ID jev-1.14.0, pinned, never an alias; it is the body's model field."""
    assert C.MODEL == "jev-1.14.0"
    stub.script.append(_ok())
    out = C.ask({"question": "q", "section": "s"}, Q, deadline_s=5)
    req = stub.seen[0]
    assert req["path"] == "/v1/systemone"
    assert req["headers"]["Authorization"] == "Bearer " + FAKE_KEY
    assert req["body"] == {"model": "jev-1.14.0", "state": {"question": "q", "section": "s"}, "questions": Q}
    assert out["answers"] == {"needed": {"type": "noul", "noul": 0.9}}
    assert out["usage"] == {"input_tokens": 40, "output_tokens": 2}
    assert out["request_id"] == "req_1" and out["attempts"] == 1 and isinstance(out["ms"], int)


def test_choice_answer_keeps_probabilities(C, stub):
    stub.script.append((200, {}, {"model": "jev-1.14.0", "answers": {"page": {"type": "choice", "choice": "a",
                       "confidence": 0.8, "probabilities": {"a": 0.9, "b": 0.1}}}, "usage": {"input_tokens": 1, "output_tokens": 1}}))
    out = C.ask("s", {"page": {"type": "choice", "instructions": "Which?", "criteria": {"a": "A", "b": "B"}}}, 5)
    assert out["answers"]["page"] == {"type": "choice", "choice": "a", "probabilities": {"a": 0.9, "b": 0.1}}


def test_request_id_falls_back_to_local_uuid(C, stub):
    out = C.ask("s", Q, 5)
    assert out["request_id"].startswith("local:") and len(out["request_id"]) == len("local:") + 36
    stub.script.append(_ok(rid=None))
    stub.script[-1][1]["x-request-id"] = "xr_9"
    assert C.ask("s", Q, 5)["request_id"] == "xr_9"


def test_answer_missing_a_question_is_unavailable(C, stub):
    stub.script.append((200, {}, {"model": "jev-1.14.0", "answers": {}, "usage": {}}))
    with pytest.raises(C.Unavailable) as e:
        C.ask("s", Q, 5)
    assert e.value.reason == "answers missing"


# --- failures fall back ----------------------------------------------------------------------------------------
def test_no_key_raises_unavailable_without_network(C, monkeypatch):
    """No key: Unavailable("no key") before any socket opens, against the real default base."""
    monkeypatch.delenv("TYPESAFE_API_KEY", raising=False)
    monkeypatch.delenv("TYPESAFE_API_BASE", raising=False)
    opened = []
    monkeypatch.setattr(socket.socket, "connect", lambda self, *a: opened.append(a) or (_ for _ in ()).throw(OSError("blocked")))
    monkeypatch.setattr(socket, "create_connection", lambda *a, **k: opened.append(a) or (_ for _ in ()).throw(OSError("blocked")))
    with pytest.raises(C.Unavailable) as e:
        C.ask("s", Q, 5)
    assert e.value.reason == "no key" and opened == []
    with pytest.raises(C.Unavailable):
        C.ask_many("s", Q, 5)
    assert opened == []


@pytest.mark.parametrize("status", [429, 529])
def test_retries_429_and_529_then_succeeds(C, stub, status, monkeypatch):
    """docs/api__errors.md#Handling rate limits: retry 429 and 529 with exponential backoff; backoff is 0.25 s
    doubling with jitter, retry-after honored when sent."""
    waits = []
    C.SLEEP = waits.append
    monkeypatch.setattr(C.random, "uniform", lambda a, b: 0.0)  # no jitter, to see the doubling
    stub.script += [(status, {}, {"detail": "busy"})] * 2 + [_ok()]
    out = C.ask("s", Q, 5)
    assert out["attempts"] == 3 and len(stub.seen) == 3 and out["answers"]["needed"]["noul"] == 0.9
    assert waits == [0.25, 0.5]
    waits.clear()
    stub.script += [(status, {"retry-after": "1.5"}, {"detail": "slow down"}), _ok()]
    C.ask("s", Q, 5)
    assert waits == [1.5]


@pytest.mark.parametrize("deadline", [8.0, 1.2])
def test_gives_up_at_deadline(C, stub, deadline, monkeypatch):
    """A lookup spends at most 8 s on Jev across retries, a hook check 1.2 s. Waits run on a clock the
    test moves, so the 8 s case takes no real 8 s; every attempt and wait together fit inside the deadline."""
    now = [0.0]
    real = time.monotonic
    base = real()
    monkeypatch.setattr(C, "CLOCK", lambda: real() - base + now[0])
    C.SLEEP = lambda s: now.__setitem__(0, now[0] + s)
    monkeypatch.setattr(C.random, "uniform", lambda a, b: b)  # the longest jitter
    stub.always = (529, {}, {"detail": "overloaded"})
    with pytest.raises(C.Unavailable) as e:
        C.ask("s", Q, deadline)
    assert e.value.reason == "deadline"
    assert C.CLOCK() <= deadline and len(stub.seen) >= 2


def test_slow_answer_stops_at_the_deadline(C, stub):
    """One attempt's timeout is what is left of the deadline: a 2 s answer under a 1.2 s deadline stops near 1.2 s."""
    stub.delay = 2.0
    t = time.monotonic()
    with pytest.raises(C.Unavailable) as e:
        C.ask("s", Q, deadline_s=1.2)
    assert e.value.reason == "timeout" and time.monotonic() - t < 1.6


def test_trickled_answer_stops_at_the_deadline(C, stub, monkeypatch):
    """The deadline caps the whole call, not each socket wait: a body sent a few bytes at a time, each piece well
    inside the timeout, that would finish past a 0.6 s deadline returns Unavailable("deadline") at the deadline (not
    when the body ends, about 1.1 s), with one fallback line."""
    lines = []
    monkeypatch.setattr(C.usage_log, "write", lambda name, **f: lines.append((name, f)))
    stub.trickle = (0.1, 12)  # the default answer is about 130 bytes: 11 pieces, about 1.1 s in all
    t = time.monotonic()
    with pytest.raises(C.Unavailable) as e:
        C.ask("s", Q, deadline_s=0.6)
    assert time.monotonic() - t < 0.6 + 0.3
    assert e.value.reason == "deadline"
    assert C.RUN["calls"][-1]["error"] == "deadline"
    time.sleep(0.8)  # the cut-off reply finishes; it must write nothing more
    assert lines == [("jev_fallback", {"reason": "deadline"})]


def test_hung_before_first_byte_stops_at_the_deadline(C, stub, monkeypatch):
    """A name lookup (which a socket timeout does not cover) that hangs holds the call no longer than the deadline."""
    lines = []
    monkeypatch.setattr(C.usage_log, "write", lambda name, **f: lines.append((name, f)))

    def slow_lookup(*a, **k):
        time.sleep(1.5)
        raise OSError("lookup gave up")
    monkeypatch.setattr(socket, "getaddrinfo", slow_lookup)
    t = time.monotonic()
    with pytest.raises(C.Unavailable) as e:
        C.ask("s", Q, deadline_s=0.6)
    assert time.monotonic() - t < 0.6 + 0.3
    assert e.value.reason == "deadline" and len(stub.seen) == 0
    time.sleep(1.2)  # the lookup fails late; it must write nothing more
    assert lines == [("jev_fallback", {"reason": "deadline"})]


@pytest.mark.parametrize("body", [[], {"answers": {"needed": 0.7}}, {"model": "jev-1.14.0", "answers": [0.7]}],
                         ids=["list", "answer-not-dict", "answers-not-dict"])
def test_malformed_success_body_is_unavailable(C, stub, body):
    """A 200 whose body is not a JSON object, or whose answers are not objects, falls back like any other failure,
    and its record names it."""
    stub.script.append((200, {"request-id": "req_bad"}, body))
    with pytest.raises(C.Unavailable) as e:
        C.ask("s", Q, 5)
    assert e.value.reason == "malformed answer"
    rec = C.RUN["calls"][-1]
    assert rec["outcome"] == "unavailable" and rec["error"] == "malformed answer" and rec["request_id"] == "req_bad"


def test_success_body_not_json_is_malformed_not_network(C, stub):
    """A 200 whose body is not JSON is a bad reply from the service, not a network failure."""
    stub.script.append((200, {}, b"<html>oops</html>"))
    with pytest.raises(C.Unavailable) as e:
        C.ask("s", Q, 5)
    assert e.value.reason == "malformed answer" and C.RUN["calls"][-1]["error"] == "malformed answer"


@pytest.mark.parametrize("status,reason", [(401, "401"), (422, "http 422"), (500, "http 500"), (402, "http 402")])
def test_401_and_422_do_not_retry(C, stub, status, reason):
    """docs/api__errors.md#Errors: only 429 and 529 are retried; every other status falls back after one request."""
    stub.script.append((status, {}, {"detail": "x"}))
    with pytest.raises(C.Unavailable) as e:
        C.ask("s", Q, 5)
    assert e.value.reason == reason and len(stub.seen) == 1


def test_400_max_tokens_exceeded_is_unavailable_not_retried(C, stub):
    """docs/api__errors.md#Errors: 400 with max_tokens_exceeded means the request is longer than the context length."""
    stub.script.append((400, {}, {"error": {"type": "max_tokens_exceeded", "message": "too long"}}))
    with pytest.raises(C.Unavailable) as e:
        C.ask("s", Q, 5)
    assert e.value.reason == "http 400 max_tokens_exceeded" and len(stub.seen) == 1
    stub.script.append((400, {}, {"detail": "bad utf-8"}))
    with pytest.raises(C.Unavailable) as e:
        C.ask("s", Q, 5)
    assert e.value.reason == "http 400" and len(stub.seen) == 2


def test_fallback_logs_one_line(C, stub, monkeypatch):
    lines = []
    monkeypatch.setattr(C.usage_log, "write", lambda name, **f: lines.append((name, f)))
    stub.script.append((401, {}, {"detail": "bad key"}))
    with pytest.raises(C.Unavailable):
        C.ask("s", Q, 5)
    assert lines == [("jev_fallback", {"reason": "401"})]


def _real_log(C, monkeypatch, tmp_path):
    """Point the client's usage log at a temporary folder that does not exist yet; return the logs folder."""
    monkeypatch.delenv("JEV_LOG", raising=False)
    monkeypatch.setattr(C.usage_log, "DATA", str(tmp_path / "data"))
    return tmp_path / "data" / "logs"


def test_fallback_log_folders_are_owner_only(C, stub, monkeypatch, tmp_path):
    """A fallback line makes the log folder, and any folder above it that is missing, readable by the owner only."""
    logs = _real_log(C, monkeypatch, tmp_path)
    stub.script.append((401, {}, {"detail": "bad key"}))
    with pytest.raises(C.Unavailable):
        C.ask("s", Q, 5, session="abc")
    assert (logs / "jev_fallback.jsonl").exists()
    assert oct(os.stat(logs).st_mode & 0o777) == "0o700" and oct(os.stat(logs.parent).st_mode & 0o777) == "0o700"


def test_fallback_writes_nothing_when_log_is_false(C, stub, monkeypatch, tmp_path):
    logs = _real_log(C, monkeypatch, tmp_path)
    stub.script.append((401, {}, {"detail": "bad key"}))
    with pytest.raises(C.Unavailable) as e:
        C.ask("s", Q, 5, log=False)
    assert e.value.reason == "401" and not logs.parent.exists()
    with pytest.raises(C.Unavailable):
        C.ask_many("s", {"q": "x" * 200000}, 5, log=False)  # too large, caught before any request
    assert not logs.parent.exists()


def test_fallback_writes_nothing_without_a_session_id(C, stub, monkeypatch, tmp_path):
    """A hook with no session id (a test run, hand-piped JSON) passes session=None: no line, no folder."""
    logs = _real_log(C, monkeypatch, tmp_path)
    monkeypatch.delenv("TYPESAFE_API_KEY")
    with pytest.raises(C.Unavailable) as e:
        C.ask("s", Q, 5, session=None)
    assert e.value.reason == "no key" and not logs.parent.exists()
    with pytest.raises(C.Unavailable):
        C.ask_many("s", Q, 5, session=None)
    assert not logs.parent.exists()


def test_fallback_line_records_the_session_a_caller_passed(C, stub, monkeypatch):
    lines = []
    monkeypatch.setattr(C.usage_log, "write", lambda name, **f: lines.append((name, f)))
    stub.script.append((401, {}, {"detail": "bad key"}))
    with pytest.raises(C.Unavailable):
        C.ask("s", Q, 5, session="abc")
    assert lines == [("jev_fallback", {"reason": "401", "session": "abc"})]


def test_fallback_file_is_owner_only_even_when_it_already_exists(C, stub, monkeypatch, tmp_path):
    """The file is created 0600, like the hooks' log_event files; an older 0644 file is tightened on the next write."""
    logs = _real_log(C, monkeypatch, tmp_path)
    stub.script.extend([(401, {}, {"detail": "bad key"})] * 2)
    with pytest.raises(C.Unavailable):
        C.ask("s", Q, 5, session="abc")
    f = logs / "jev_fallback.jsonl"
    assert oct(os.stat(f).st_mode & 0o777) == "0o600"
    os.chmod(f, 0o644)
    with pytest.raises(C.Unavailable):
        C.ask("s", Q, 5, session="abc")
    assert oct(os.stat(f).st_mode & 0o777) == "0o600" and len(f.read_text().splitlines()) == 2


def test_fallback_line_is_written_for_a_caller_with_no_hook_session(C, stub, monkeypatch, tmp_path):
    """The command-line scripts pass neither argument: they still log their one fallback line."""
    logs = _real_log(C, monkeypatch, tmp_path)
    monkeypatch.delenv("TYPESAFE_API_KEY")
    with pytest.raises(C.Unavailable):
        C.ask_many("s", Q, 5)
    assert json.loads((logs / "jev_fallback.jsonl").read_text().splitlines()[0])["reason"] == "no key"


def test_key_never_in_record_or_log(C, stub, monkeypatch, tmp_path):
    lines = []
    monkeypatch.setattr(C.usage_log, "write", lambda name, **f: lines.append(json.dumps([name, f])))
    monkeypatch.setenv("JEV_SOURCES_JEV_RECORDS", str(tmp_path / "rec.jsonl"))
    C.start_run()
    stub.script.append((401, {}, {"detail": "bad key " + FAKE_KEY}))
    with pytest.raises(C.Unavailable) as e:
        C.ask("s", Q, 5)
    stub.script.append((400, {}, {"error": {"type": "max_tokens_exceeded", "message": FAKE_KEY}}))
    with pytest.raises(C.Unavailable) as e2:
        C.ask("s", Q, 5)
    out = C.ask("s", Q, 5)
    C.write_record("q", "docs/x#H", "needed", noul=0.5)
    seen = " ".join([str(e.value), str(e2.value), json.dumps(out), json.dumps(C.RUN), *lines,
                     (tmp_path / "rec.jsonl").read_text()])
    assert lines and FAKE_KEY not in seen


def test_key_read_once(C, stub, monkeypatch):
    C.ask("s", Q, 5)
    monkeypatch.setenv("TYPESAFE_API_KEY", "changed-later")
    C.ask("s", Q, 5)
    assert stub.seen[1]["headers"]["Authorization"] == "Bearer " + FAKE_KEY


# --- size and packing ------------------------------------------------------------------------------------------
# Measured live 2026-12-13 (one front request, option lists of section text): 2.98 to 3.04 bytes per token;
# a 219,971-byte request was refused with 400 max_tokens_exceeded while characters / 4 called it 55k tokens.
MEASURED_BYTES_PER_TOKEN = 2.98


def test_tokens_use_the_measured_characters_per_token(C):
    assert C.tokens("x" * 2900) == 1000
    assert C.tokens({"a": "b"}) == int(len(json.dumps({"a": "b"})) / 2.9)


def test_ask_many_splits_past_request_limit(C, stub):
    """docs/models.md#Context length: 64k per request. Questions totaling over 64,000 tokens go in 2 or more requests,
    each under 64,000 (at the API's measured rate too), every state identical."""
    state = "s" * int(2.9 * 20000)
    qs = {f"q{i}": {"type": "noul", "instructions": "x" * int(2.9 * 10000)} for i in range(6)}  # 80,000 with the state
    assert C.tokens(state) + sum(C.tokens(q) for q in qs.values()) > 64000
    out = C.ask_many(state, qs, 5)
    assert len(stub.seen) >= 2 and all(r["body"]["state"] == state for r in stub.seen)
    for r in stub.seen:
        assert C.tokens(r["body"]["state"]) + sum(C.tokens(q) for q in r["body"]["questions"].values()) < 64000
        assert len(json.dumps(r["body"])) / MEASURED_BYTES_PER_TOKEN < 64000
    assert set(out["answers"]) == set(qs) and len(out["calls"]) == len(stub.seen)
    assert out["usage"]["input_tokens"] == 10 * len(stub.seen)


def test_one_request_when_everything_fits(C, stub):
    qs = {f"q{i}": {"type": "noul", "instructions": "x" * 100} for i in range(50)}
    out = C.ask_many("s" * 1000, qs, 5)
    assert len(stub.seen) == 1 and len(out["calls"]) == 1 and set(out["answers"]) == set(qs)


def test_ask_many_per_request_cap(C, stub):
    """per_request caps the questions in each request."""
    qs = {f"q{i}": {"type": "noul", "instructions": "x"} for i in range(5)}
    out = C.ask_many("s", qs, 5, per_request=2)
    assert [len(r["body"]["questions"]) for r in stub.seen] == [2, 2, 1] and set(out["answers"]) == set(qs)
    stub.seen.clear()
    C.ask_many("s", qs, 5, per_request=1)
    assert [len(r["body"]["questions"]) for r in stub.seen] == [1] * 5


def test_question_over_32k_is_refused_not_sent(C, stub):
    """docs/models.md#Context length: 32k per question (the state plus any one question)."""
    big = {"big": {"type": "noul", "instructions": "x" * int(2.9 * 13000)}}
    for call in (C.ask, C.ask_many):
        with pytest.raises(C.Unavailable) as e:
            call("s" * int(2.9 * 20000), big, 5)
        assert e.value.reason == "too large"
    assert stub.seen == []


# --- records ---------------------------------------------------------------------------------------------------
def test_record_has_id_model_questions_tokens_ms_outcome(C, stub, monkeypatch):
    """One record per request (a trace of each call), with the response's model field (docs/models.md#Current
    models) beside the pinned one, so a run can show which model answered."""
    monkeypatch.setenv("JEV_SOURCES_SETUP", "rerank")
    C.start_run()
    C.ask_many("s", {f"q{i}": {"type": "noul", "instructions": "x"} for i in range(3)}, 5, per_request=2,
               cutoff={"rerank": 0.7})
    assert len(C.RUN["calls"]) == 2
    rec = C.RUN["calls"][0]
    assert rec["request_id"].startswith("local:") and rec["model"] == "jev-1.14.0"
    assert rec["requested_model"] == "jev-1.14.0" and rec["questions"] == ["q0", "q1"]
    assert rec["usage"] == {"input_tokens": 10, "output_tokens": 1} and isinstance(rec["ms"], int)
    assert rec["outcome"] == "answered" and rec["attempts"] == 1
    assert rec["switches"] == ["rerank"] and rec["cutoff"] == {"rerank": 0.7}
    assert rec["values"] == {"q0": 0.5, "q1": 0.5} and len(rec["commit"]) == 40
    stub.script.append(_ok(model="jev-1.13.0"))
    C.ask("s", Q, 5)
    assert C.RUN["calls"][-1]["model"] == "jev-1.13.0"  # what the response says, never copied from the request
    stub.script.append((500, {"request-id": "req_err"}, {"detail": "x"}))
    with pytest.raises(C.Unavailable):
        C.ask("s", Q, 5)
    bad = C.RUN["calls"][-1]
    assert bad["outcome"] == "unavailable" and bad["error"] == "http 500" and bad["values"] == {}
    assert bad["request_id"] == "req_err" and bad["model"] is None


def test_note_adds_a_trace_entry(C):
    C.start_run()
    C.note("docs/x#H", 0, "needed", True, 0.8, "kept")
    assert C.RUN["jev"] == [{"section": "docs/x#H", "call": 0, "question": "needed", "shortlisted": True,
                             "noul": 0.8, "outcome": "kept"}]
    with pytest.raises(ValueError):
        C.note("docs/x#H", 0, "needed", True, 0.8, "maybe")
    C.start_run()
    C.RUN["reason"] = "injected"
    C.start_run()
    assert C.RUN == {"jev": [], "calls": [], "unsure": [], "reason": None}


# --- redact ----------------------------------------------------------------------------------------------------
def test_redact_removes_email_and_key_shapes_and_caps_2000():
    sys.modules.pop("jev_client", None)
    import jev_client as C
    t = "mail a.b@example.com key sk-abcdefghijklmnopqrstuvwx1234 and ts_live_ABCDEFGHIJKLMNOPQRSTUVWXYZ012345 " \
        "auth Bearer abc.def ok"
    out = C.redact(t)
    assert "example.com" not in out and "sk-abc" not in out and "ts_live" not in out and "abc.def" not in out
    assert out.endswith("ok") and "[email]" in out and "[key]" in out
    assert C.redact("How do I pin jev-1.14.0?") == "How do I pin jev-1.14.0?"
    assert len(C.redact("word " * 1000)) == 2000
    assert len(C.redact("word " * 1000, cap=50)) == 50


# --- replay and records file -----------------------------------------------------------------------------------
def test_records_file_gets_one_line_per_answer(C, tmp_path, monkeypatch):
    f = tmp_path / "rec.jsonl"
    monkeypatch.setenv("JEV_SOURCES_JEV_RECORDS", str(f))
    C.write_record("How many questions per call?", "docs/x.md#H", "needed", noul=0.8)
    C.write_record("How many questions per call?", None, "page", probabilities={"a": 1.0})
    rows = [json.loads(l) for l in f.read_text().splitlines()]
    h = hashlib.sha256("How many questions per call?".encode()).hexdigest()
    assert rows == [{"request": h, "section": "docs/x.md#H", "question": "needed", "noul": 0.8},
                    {"request": h, "section": None, "question": "page", "probabilities": {"a": 1.0}}]
    monkeypatch.delenv("JEV_SOURCES_JEV_RECORDS")
    C.write_record("x", "a", "needed", noul=0.1)  # unset: nothing written, nothing raised
    assert len(f.read_text().splitlines()) == 2


def test_replay_reads_by_request_section_question(C, tmp_path, monkeypatch):
    h = hashlib.sha256(b"q one").hexdigest()
    f = tmp_path / "rep.jsonl"
    f.write_text("\n".join(json.dumps(r) for r in [
        {"request": h, "section": "a", "question": "needed", "noul": 0.9},
        {"request": "other", "section": "a", "question": "needed", "noul": 0.1},
        {"request": h, "section": "batch-1", "question": "page", "probabilities": {"x": 0.7, "y": 0.3}},
        {"section": "b", "question": "needed", "noul": 0.4}]) + "\n")
    monkeypatch.setenv("JEV_SOURCES_JEV_REPLAY", str(f))
    assert C.replaying()
    assert C.replay_value("q one", "a", "needed") == 0.9
    assert C.replay_value("q one", "batch-1", "page") == {"x": 0.7, "y": 0.3}
    assert C.replay_value("any request", "b", "needed") == 0.4  # December's rows have no request key
    with pytest.raises(C.ReplayMissing):
        C.replay_value("q one", "zzz", "needed")


def test_replay_never_calls(C, stub, tmp_path, monkeypatch):
    f = tmp_path / "rep.jsonl"
    f.write_text("")
    monkeypatch.setenv("JEV_SOURCES_JEV_REPLAY", str(f))
    for call in (C.ask, C.ask_many):
        with pytest.raises(C.ReplayMissing):
            call("s", Q, 5)
    assert stub.seen == []
    assert not issubclass(C.ReplayMissing, C.Unavailable)  # a missing record stops the run, never a fallback


# --- part tables and freeze_hash -------------------------------------------------------------------------------
PARTS = {"rerank", "rerank-narrow", "rerank-chain", "free-trim", "front", "front-pages", "front-page-nouls",
         "tag-map", "tag-words", "words-only", "closeness", "topics", "examples", "intent", "intent-docs", "intent-router"}


def test_part_tables_cover_every_part(C):
    assert set(C.PART_MODULES) == PARTS and set(C.CUTOFF_SLOTS) == PARTS
    assert C.CUTOFF_SLOTS["rerank"] == ("rerank", "contradicts", "injection")
    assert C.CUTOFF_SLOTS["front"] == ("front_top", "front_companion", "rerank", "rerank_chain", "contradicts", "injection")
    assert C.CUTOFF_SLOTS["intent-router"] == ("router_companion", "router_top", "intent_build", "intent_how")
    assert C.CUTOFF_SLOTS["topics"] == () and C.PART_MODULES["intent-router"] == "hook_rules"


def test_part_module_imported_only_when_hashed(monkeypatch):
    for name in ("jev_client", "rerank", "front", "tag_topics", "hook_rules"):
        monkeypatch.delitem(sys.modules, name, raising=False)
    import jev_client
    assert not {"rerank", "front", "tag_topics", "hook_rules"} & set(sys.modules)
    sys.modules.pop("jev_client", None)


def _stub_part(monkeypatch, name):
    """A part module that reads wording, criteria, layout, qset and arms from settings, as the plan's Interfaces say."""
    m = types.ModuleType(name)
    m.questions = lambda part, s: {q: {"type": "noul", "instructions": f"{s.get('wording')} {s.get('layout')} {{section}}",
                                       "criteria": s.get("criteria"), "arms": sorted(s.get("arms") or [])}
                                   for q in (s.get("qset") or "needed").split("+")}
    m.state_keys = lambda part, s: ["question", "section"]
    monkeypatch.setitem(sys.modules, name, m)
    return m


def test_freeze_hash_stable_and_changes_with_each_input(C, monkeypatch, tmp_path):
    """Same arguments, same hash; each tuned input moves it; a missing slot raises KeyError. Runs against a stub part
    module and temporary copies of both data files, so it passes before any part module or the bank exists."""
    m = _stub_part(monkeypatch, "rerank")
    hooks = _stub_part(monkeypatch, "hook_rules")
    bank, topics = tmp_path / "example_bank.json", tmp_path / "topics.json"
    bank.write_bytes(b'{"examples": ["How do I ask two questions?"]}')
    hand = [{"name": "Noul", "match": ["noul"], "paths": ["docs/a.md"]}, {"name": "Yes/no", "match_of": "Noul"}]
    gen = [{"name": "Page (page: docs/z.md)", "match": ["zz"], "paths": ["docs/z.md"]}]
    topics.write_text(json.dumps({"topics": hand + gen}))
    monkeypatch.setattr(C, "BANK_PATH", str(bank))
    monkeypatch.setattr(C, "TOPICS_PATH", str(topics))

    s = {"wording": 1, "criteria": False, "layout": "field", "qset": "needed", "arms": ["injected-criteria-examples"]}
    cut = {"rerank": 0.7, "contradicts": 0.8, "injection": 0.3}
    h = C.freeze_hash("rerank", s, cut)
    assert h == C.freeze_hash("rerank", dict(s), dict(cut)) and len(h) == 64
    assert h == hashlib.sha256(json.dumps({"model": "jev-1.14.0", "switch": "rerank",
        "questions": m.questions("rerank", s), "state_keys": ["question", "section"], "cutoffs": cut, "data": None},
        sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    assert C.freeze_hash("rerank", s, dict(cut, unrelated=0.1)) == h  # another part's slot is not this part's
    for key, value in (("wording", 2), ("criteria", True), ("layout", "list"), ("qset", "needed+specific"),
                       ("arms", ["state-request-only"])):
        assert C.freeze_hash("rerank", dict(s, **{key: value}), cut) != h, key
    for slot in cut:
        assert C.freeze_hash("rerank", s, dict(cut, **{slot: 0.99})) != h, slot
        with pytest.raises(KeyError):
            C.freeze_hash("rerank", s, {k: v for k, v in cut.items() if k != slot})
    monkeypatch.setattr(m, "state_keys", lambda part, s: ["request", "section"])
    assert C.freeze_hash("rerank", s, cut) != h
    monkeypatch.setattr(m, "state_keys", lambda part, s: ["question", "section"])
    monkeypatch.setattr(C, "MODEL", "jev-1.13.0")
    assert C.freeze_hash("rerank", s, cut) != h
    monkeypatch.setattr(C, "MODEL", "jev-1.14.0")
    assert C.freeze_hash("rerank", s, cut) == h

    hcut = {"prompt": {"examples": 0.5}, "dispatch": {"examples": 0.5}}
    eh = C.freeze_hash("examples", {}, hcut)
    assert C.freeze_hash("examples", {}, {"prompt": {"examples": 0.5}, "dispatch": {"examples": 0.51}}) != eh
    with pytest.raises(KeyError):
        C.freeze_hash("examples", {}, {"prompt": {"examples": 0.5}})
    bank.write_bytes(b'{"examples": ["How do I ask two questions?"]} ')  # one byte added
    assert C.freeze_hash("examples", {}, hcut) != eh

    tcut = {"prompt": {}, "dispatch": {}}
    th = C.freeze_hash("topics", {}, tcut)
    hand[0]["tags"], hand[0]["wordings"], gen[0]["match"] = [{"id": "x", "noul": 0.9}], ["noul question"], ["changed"]
    topics.write_text(json.dumps({"topics": hand + gen}))
    assert C.freeze_hash("topics", {}, tcut) == th  # applied tags, wordings and generated pages never move it
    hand[0]["match"] = ["noul", "yes/no"]
    topics.write_text(json.dumps({"topics": hand + gen}))
    assert C.freeze_hash("topics", {}, tcut) != th
    assert hooks.questions  # the hook rules stub was the module hashed for both hook parts


def test_paths_private_dirs_is_the_clients_code(monkeypatch, tmp_path):
    """paths.private_dirs (jev.py's folders) is jev_client._private_dirs, so the folders are made one way."""
    import jev_client, paths
    calls = []
    monkeypatch.setattr(jev_client, "_private_dirs", lambda p: calls.append(p))
    paths.private_dirs(str(tmp_path / "x"))
    assert calls == [str(tmp_path / "x")]


# --- plumbing fixes ---------------------------------------------------------------------------------
@pytest.mark.parametrize("bad", ["-1", "nan", "inf", "-inf"])
def test_negative_or_non_finite_retry_after_uses_own_backoff(C, stub, bad, monkeypatch):
    """docs/models.md#Rate limits: follow retry-after when sent. A value that is negative or not a finite number is no
    wait at all: the 429 branch keeps its own backoff and the request goes through, with no ValueError from SLEEP."""
    waits = []
    C.SLEEP = lambda s: waits.append(s) if s >= 0 and s == s and s != float("inf") else (_ for _ in ()).throw(ValueError("bad sleep"))
    monkeypatch.setattr(C.random, "uniform", lambda a, b: 0.0)
    stub.script += [(429, {"retry-after": bad}, {"detail": "slow down"}), _ok()]
    out = C.ask("s", Q, 5)
    assert out["attempts"] == 2 and out["answers"]["needed"]["noul"] == 0.9
    assert waits == [0.25]


def test_rejected_reply_still_counts_its_billed_tokens(C, stub, monkeypatch, tmp_path):
    """docs/models.md#Current models: you pay per input token. A 200 reply that is then refused (one answer missing)
    was billed: the call record and the bundle's jev_input_tokens hold its input tokens."""
    stub.script.append((200, {}, {"model": "jev-1.14.0", "answers": {"a": {"type": "noul", "noul": 0.5}},
                                  "usage": {"input_tokens": 500, "output_tokens": 3}}))
    qs = {"a": Q["needed"], "b": Q["needed"]}
    with pytest.raises(C.Unavailable) as e:
        C.ask("s", qs, 5, log=False)
    assert e.value.reason == "answers missing"
    assert C.RUN["calls"][-1]["usage"] == {"input_tokens": 500, "output_tokens": 3}
    # the bundle sums the same records
    for m in ("jev", "rerank"):  # import them fresh, so they hold this test's jev_client
        sys.modules.pop(m, None)
    import jev
    monkeypatch.setattr(jev.paths, "DATA", str(tmp_path / "plandata"))
    C.start_run()
    stub.script.append((200, {}, {"model": "jev-1.14.0", "answers": {}, "usage": {"input_tokens": 500, "output_tokens": 3}}))
    sec = dict(id="docs/p#0", path="docs/p.md", heading="H", kind="reference", tokens=10, depth="READ FULL",
               by="keyword", needs=None, status=None, note=None)
    monkeypatch.setattr(jev.R, "route", lambda q, model=None, limit=None, per_page=None, trace=False, wide=None:
                        dict(question=q, model=model, sections=[dict(sec)], definitions=[], semantic="on"))
    monkeypatch.setattr(jev.RD, "render", lambda sid, extract_terms=None: f"CITE AS: {sid}\nlibrary text")
    monkeypatch.setattr(jev.rerank, "section_text", lambda s: {"heading": s["heading"], "text": "t"})
    monkeypatch.setenv("JEV_SOURCES_SETUP", "rerank")
    try:
        out = jev.bundle(["q"], log=False)
    finally:
        for m in ("jev", "rerank"):
            sys.modules.pop(m, None)
    assert out["path"] == "no-jev" and out["jev_input_tokens"] == 500


def test_late_reply_still_counts_its_billed_tokens(C, stub, monkeypatch):
    """A reply whose body arrived before the cut but is read past the deadline was still billed: its input tokens are
    on the record. (The clock jumps past the deadline once the stub has the request.)"""
    real = time.monotonic
    monkeypatch.setattr(C, "CLOCK", lambda: real() + (10 if stub.seen else 0))
    stub.script.append(_ok())
    with pytest.raises(C.Unavailable) as e:
        C.ask("s", Q, deadline_s=0.6)
    assert e.value.reason == "deadline"
    assert C.RUN["calls"][-1]["usage"] == {"input_tokens": 40, "output_tokens": 2}


# --- the gate round after the first review ----------------------------------------------------------------------
def test_reply_cut_short_is_unavailable_with_one_line(C, stub, monkeypatch):
    """A server or proxy that closes the connection mid-body raises http.client.IncompleteRead, which is neither
    OSError nor ValueError: the lookup falls back with one line and does not raise into the caller."""
    lines = []
    monkeypatch.setattr(C.usage_log, "write", lambda name, **f: lines.append((name, f)))
    stub.short = 50
    stub.script.append(_ok())
    with pytest.raises(C.Unavailable) as e:
        C.ask("s", Q, 5)
    assert e.value.reason == "network"
    assert lines == [("jev_fallback", {"reason": "network"})]


def test_reply_with_no_http_status_line_is_unavailable(C, stub, monkeypatch):
    """BadStatusLine is an http.client.HTTPException too."""
    import http.client
    def boom(req, timeout=None):
        raise http.client.BadStatusLine("garbage")
    monkeypatch.setattr(C.urllib.request, "urlopen", boom)
    with pytest.raises(C.Unavailable) as e:
        C.ask("s", Q, 5, log=False)
    assert e.value.reason == "network"


@pytest.mark.parametrize("usage", ["n/a", {"input_tokens": None, "output_tokens": 1}, {"input_tokens": "9"}, [1]])
def test_accepted_reply_with_odd_usage_counts_zero_not_a_crash(C, stub, usage):
    """The documented reply has integer usage; a 200 whose usage is not that gives 0 for the field instead of an
    AttributeError, or a None that jev_input_tokens later adds."""
    stub.script.append((200, {}, {"model": "jev-1.14.0", "answers": {"needed": {"type": "noul", "noul": 0.9}},
                                  "usage": usage}))
    out = C.ask("s", Q, 5, log=False)
    assert all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in out["usage"].values())
    assert out["usage"]["input_tokens"] == 0


def test_ask_many_deadline_spans_batches_and_keeps_earlier_usage(C, stub, monkeypatch):
    """One deadline for all requests: three 0.5 s requests under 1.2 s end in Unavailable (one line) before the third
    returns; the answers of the first two are dropped but their billed tokens stay in RUN["calls"]."""
    lines = []
    monkeypatch.setattr(C.usage_log, "write", lambda name, **f: lines.append((name, f)))
    stub.delay = 0.5
    qs = {f"q{i}": Q["needed"] for i in range(3)}
    C.start_run()
    t = time.monotonic()
    with pytest.raises(C.Unavailable):
        C.ask_many("s", qs, 1.2, per_request=1)
    assert time.monotonic() - t < 1.2 + 0.3
    assert len(lines) == 1 and lines[0][0] == "jev_fallback"
    answered = [c for c in C.RUN["calls"] if c["outcome"] == "answered"]
    assert len(answered) == 2 and all(c["usage"] == {"input_tokens": 10, "output_tokens": 1} for c in answered)
    assert C.RUN["calls"][-1]["outcome"] == "unavailable"


def test_commit_is_resolved_before_the_callers_clock_starts(C, stub, monkeypatch):
    """The git call for the record's commit sits outside every deadline: start_run resolves it, and ask_many does
    before it reads its clock."""
    seen = []
    real_run = C.subprocess.run
    monkeypatch.setattr(C, "_COMMIT", None)
    reads = []
    monkeypatch.setattr(C, "CLOCK", lambda: reads.append(1) or time.monotonic())
    def spy(*a, **k):
        seen.append(len(reads))
        return real_run(*a, **k)
    monkeypatch.setattr(C.subprocess, "run", spy)
    C.ask_many("s", Q, 5, log=False)
    assert seen == [0]  # the one git call came before any clock read
    monkeypatch.setattr(C, "_COMMIT", None)
    del seen[:]
    C.start_run()
    assert len(seen) == 1 and C._COMMIT is not None


def test_reply_landing_after_the_deadline_still_counts_its_billed_tokens(C, stub):
    """The request was sent and billed; the caller gave up at the deadline and the reply lands afterwards. The worker
    hands the reply's usage to the call record when it lands (the record already says "deadline")."""
    stub.trickle = (0.1, 20)  # each wait is under the socket timeout; the whole body takes about a second
    stub.script.append(_ok())
    with pytest.raises(C.Unavailable) as e:
        C.ask("s", Q, deadline_s=0.3, log=False)
    assert e.value.reason == "deadline"
    rec = C.RUN["calls"][-1]
    assert rec["outcome"] == "unavailable" and rec["usage"] == {"input_tokens": 0, "output_tokens": 0}
    end = time.monotonic() + 5
    while rec["usage"]["input_tokens"] == 0 and time.monotonic() < end:
        time.sleep(0.02)
    assert rec["usage"] == {"input_tokens": 40, "output_tokens": 2}
