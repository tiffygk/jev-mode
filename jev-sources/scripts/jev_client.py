"""The one Jev caller for the v3 parts: POST /v1/systemone, size checks, retries, one record per request, the replay
and records files, and freeze_hash. Parts call Jev through it only when a switch in setups.py turns them on.

Every failure (no key, 401, any other 4xx, a 5xx other than 529, 429 or 529 past the deadline, a timeout, a reply
finished past the deadline, a 200 whose body is not JSON or whose answers are not objects) raises
Unavailable(reason) and logs one line; the caller falls back to today's behavior. With JEV_SOURCES_JEV_REPLAY set,
nothing is called: parts read recorded values with replay_value, and a missing record raises ReplayMissing, which is
an error that stops the run, never a fallback. Cutoffs come from the cutoffs file only (no environment variable)."""
from __future__ import annotations

import hashlib, importlib, math, importlib.util, json, os, random, re, subprocess, sys, time, urllib.error, urllib.request, uuid
import http.client, socket, threading

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import setups
import usage_log

SCRIPTS = os.path.dirname(os.path.abspath(__file__))
CODE = os.path.dirname(SCRIPTS)

# Pinned version, never an alias; the ID is from docs/models.md#Current models.
MODEL = "jev-1.14.0"
# docs/primitives__noul.md#Request structure names https://api.typesafe.ai/v1/systemone; tests point the base at a stub.
DEFAULT_BASE = "https://api.typesafe.ai"
PATH = "/v1/systemone"
# docs/models.md#Current models and #Context length: 64k per request (state plus all questions), 32k per question
# (state plus any one question). Sizes are estimated at CHARS_PER_TOKEN characters per token: measured live
# on a front request (2.98 to 3.04 bytes per token; characters / 4 called a 73k-token request 55k and the API refused
# it with 400 max_tokens_exceeded), rounded down to 2.9 for margin. Measured on one request shape (front option
# lists); recheck it on the first other request shape.
CHARS_PER_TOKEN = 2.9
PER_REQUEST_TOKENS = 64000
PER_QUESTION_TOKENS = 32000
# docs/api__errors.md#Handling rate limits: retry 429 and 529 with exponential backoff; docs/models.md#Rate limits:
# follow retry-after when sent. Other statuses (docs/api__errors.md#Errors) are not retried. Backoff is 0.25 s
# doubling with jitter, inside the caller's deadline (8 s for a lookup, 1.2 s for a hook check).
RETRY_STATUSES = (429, 529)
BACKOFF_S = 0.25
SLEEP = time.sleep  # tests replace it to count waits
CLOCK = time.monotonic  # tests replace it to move time without waiting

# Where each part's questions live, and which cutoff slots belong to it (see CUTOFF_SLOTS).
PART_MODULES = {
    "rerank": "rerank", "rerank-narrow": "rerank", "rerank-chain": "rerank", "free-trim": "rerank",
    "front": "front", "front-pages": "front", "front-page-nouls": "front",
    "tag-map": "tag_topics", "tag-words": "tag_topics", "words-only": "tag_topics",
    "closeness": "hook_rules", "topics": "hook_rules", "examples": "hook_rules",
    "intent": "hook_rules", "intent-docs": "hook_rules", "intent-router": "hook_rules",
}
# A front part also hashes the back end every front lookup runs (jev.arm): rerank, or rerank_chain with that switch on,
# and contradicts.
CUTOFF_SLOTS = {
    "rerank": ("rerank", "contradicts", "injection"),
    "rerank-narrow": ("rerank_narrow", "contradicts", "injection"),
    "rerank-chain": ("rerank_chain", "contradicts", "injection"),
    "front": ("front_top", "front_companion", "rerank", "rerank_chain", "contradicts", "injection"),
    "front-pages": ("front_page_top", "front_section_top", "front_companion", "rerank", "rerank_chain", "contradicts",
                    "injection"),
    "front-page-nouls": ("front_page_noul", "front_companion", "rerank", "rerank_chain", "contradicts", "injection"),
    "free-trim": ("free_trim",),
    "tag-map": ("tag", "per_topic"),
    "tag-words": ("tag", "per_topic", "wording"),
    "words-only": ("wording",),
    "closeness": ("closeness",),
    "topics": (),
    "examples": ("examples",),
    "intent": ("intent_build", "intent_how"),
    "intent-docs": ("intent_docs",),
    "intent-router": ("router_companion", "router_top", "intent_build", "intent_how"),
}
HOOKS = ("prompt", "dispatch")  # a hook rule's cutoffs are kept per hook, and both are hashed
HOOK_RULES_PATH = os.path.join(CODE, "hooks", "hook_rules.py")
BANK_PATH = os.path.join(CODE, "hooks", "example_bank.json")
TOPICS_PATH = os.path.join(CODE, "topics.json")
OUTCOMES = ("kept", "cut", "forced", "fallback")

# One lookup's Jev activity, kept for jev.bundle to report: trace["jev"] entries, one record per request,
# unsure section ids (always empty in v3: nothing appends to it), and reason: why a lookup that got answers still took the free bundle (an injected request, a
# bounds check), which jev_reason reports ahead of any request error.
RUN = {"jev": [], "calls": [], "unsure": [], "reason": None}


class Unavailable(Exception):
    """Jev gave no usable answer; the caller falls back. reason never holds the key or a response body."""
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class ReplayMissing(RuntimeError):
    """A replay has no record for a lookup, or a part asked Jev during a replay. Stops the run."""


def start_run():
    _commit()  # resolved here, so a lookup's git call is not counted against its Jev deadline
    RUN["jev"], RUN["calls"], RUN["unsure"], RUN["reason"] = [], [], [], None


def note(section, call, question, shortlisted, noul, outcome):
    """One trace["jev"] entry, added by a part for each answer it acts on."""
    if outcome not in OUTCOMES:
        raise ValueError(f"outcome must be one of {OUTCOMES}: {outcome}")
    RUN["jev"].append({"section": section, "call": call, "question": question, "shortlisted": shortlisted,
                       "noul": noul, "outcome": outcome})


# --- the key, read once ----------------------------------------------------------------------------------------
_KEY = None
_KEY_READ = False


def _key():
    global _KEY, _KEY_READ
    if not _KEY_READ:
        _KEY, _KEY_READ = os.environ.get("TYPESAFE_API_KEY") or None, True
    return _KEY


_COMMIT = None


def _commit():
    global _COMMIT
    if _COMMIT is None:
        try:
            _COMMIT = subprocess.run(["git", "-C", SCRIPTS, "rev-parse", "HEAD"], capture_output=True, text=True,
                                     timeout=5).stdout.strip() or "unknown"
        except (OSError, subprocess.SubprocessError):
            _COMMIT = "unknown"
    return _COMMIT


def tokens(x) -> int:
    """Estimated tokens: characters / CHARS_PER_TOKEN, of the text or of its JSON."""
    return int(len(x if isinstance(x, str) else json.dumps(x)) / CHARS_PER_TOKEN)


def _fits(state, questions) -> bool:
    s = tokens(state)
    qs = [tokens(q) for q in questions.values()]
    return s + sum(qs) <= PER_REQUEST_TOKENS and all(s + q <= PER_QUESTION_TOKENS for q in qs)


_NO_ARG = object()


def _private_dirs(path):
    """Make path and every missing folder above it owner-only (os.makedirs gives its mode to the last folder only)."""
    missing, p = [], os.path.abspath(path)
    while not os.path.isdir(p):
        missing.append(p)
        p = os.path.dirname(p)
    for d in reversed(missing):
        try:
            os.mkdir(d, 0o700)
        except FileExistsError:
            pass
    os.chmod(path, 0o700)


def _fail(reason, log=True, session=_NO_ARG):
    """The Unavailable to raise, after its one fallback line. Nothing is written when the caller turned logging off
    (log=False) or is a hook with no session id (session=None: a test run or hand-piped JSON). A caller that passes
    neither (the command-line scripts) logs, with no session field. The log folder is made owner-only first."""
    if log and session is not None:
        if os.environ.get("JEV_LOG") != "off":  # usage_log.write turns itself off; the folder is made here
            try:
                _private_dirs(os.path.join(usage_log.DATA, "logs"))
            except OSError:
                pass
        usage_log.write("jev_fallback", reason=reason, **({} if session is _NO_ARG else {"session": session}))
    return Unavailable(reason)


def _answer(a):
    # docs/primitives__noul.md#Response structure: {"type": "noul", "noul": p};
    # docs/primitives__choice.md#Response structure: "choice", "confidence" and "probabilities" beside "type".
    if a.get("type") == "choice":
        return {"type": "choice", "choice": a.get("choice"), "probabilities": a.get("probabilities")}
    out = {"type": a.get("type")}
    for k in ("noul", "probabilities"):
        if k in a:
            out[k] = a[k]
    return out


def _value(a):
    return a["noul"] if "noul" in a else a.get("probabilities")


def ask(state, questions: dict, deadline_s: float, *, cutoff: dict | None = None, log: bool = True,
        session=_NO_ARG) -> dict:
    """One request. Returns {"answers", "usage", "request_id", "ms", "attempts"}; raises Unavailable on any failure,
    and adds one record to RUN["calls"] either way: "model" is the response's model field (None when nothing came
    back), "requested_model" the pinned one, "outcome" "answered" or "unavailable". During a replay it raises
    ReplayMissing and records nothing. log=False writes no fallback line; session=None (a hook with no session id)
    writes none either. A request abandoned at the deadline may still run to its end and be billed: if its reply lands
    later, its usage goes on the record then (too late for a bundle that already summed the records), and a request that
    never replies is never counted, so jev_input_tokens can under-count on a deadline hit. The deadline is nominal: a call can end up to
    0.05 s after it (the grace in _send), and the 8 s and 1.2 s budgets allow for that."""
    if replaying():
        raise ReplayMissing("JEV_SOURCES_JEV_REPLAY is set: a part asked Jev instead of reading the replay file")
    rec = {"commit": _commit(), "switches": sorted(setups.active()), "cutoff": cutoff, "requested_model": MODEL,
           "model": None, "questions": list(questions), "values": {}, "request_id": None, "ms": 0, "attempts": 0,
           "usage": {"input_tokens": 0, "output_tokens": 0}, "outcome": "unavailable"}
    RUN["calls"].append(rec)
    start = CLOCK()
    try:
        out = _send(state, questions, deadline_s, start, rec, log, session)
    except Unavailable as e:
        rec["error"] = e.reason
        rec["ms"] = int((CLOCK() - start) * 1000)
        if rec["request_id"] is None:
            rec["request_id"] = "local:" + str(uuid.uuid4())
        raise
    rec.update(values={q: _value(a) for q, a in out["answers"].items()}, request_id=out["request_id"], ms=out["ms"],
               attempts=out["attempts"], usage=out["usage"], outcome="answered")
    return out


def _error_type(raw):
    """The error type a 4xx body (bytes) names (only max_tokens_exceeded is kept); the body itself is never kept."""
    try:
        body = json.loads(raw or b"{}")
    except ValueError:
        return None
    err = body.get("error") if isinstance(body, dict) else None
    kind = err.get("type") if isinstance(err, dict) else (body.get("type") if isinstance(body, dict) else None)
    return "max_tokens_exceeded" if kind == "max_tokens_exceeded" else None


def _usage_of(raw):
    """The billed usage in a reply body (bytes): {"input_tokens", "output_tokens"}, a field that is not a number
    counted as 0, or None when the body is not a JSON object with a usage object."""
    try:
        data = json.loads(raw)
    except ValueError:
        return None
    u = data.get("usage") if isinstance(data, dict) else None
    if not isinstance(u, dict):
        return None
    return {k: u[k] if isinstance(u.get(k), (int, float)) and not isinstance(u.get(k), bool) else 0
            for k in ("input_tokens", "output_tokens")}


def _land_late(out, rec):
    """The caller stopped waiting (out["abandoned"]) and the reply landed anyway. Its input tokens were charged, so
    its usage is set in that request's record.
    Nothing else changes and nothing is logged; running it twice gives the same record."""
    u = _usage_of(out["ok"][0])
    if u is not None:
        rec["usage"] = u


def _fetch(req, timeout, out, rec):
    """Runs in a daemon thread: the whole request, name lookup and body read included, so the caller can stop waiting
    at the deadline. It fills `out` (an exception it hit, or the reply); it logs nothing. A reply that lands after the
    caller gave up (out["abandoned"]) changes only the call record's usage, which _land_late sets."""
    try:
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                out["ok"] = (r.read(), r.headers.get("request-id") or r.headers.get("x-request-id"))
            if out.get("abandoned"):
                _land_late(out, rec)
        except urllib.error.HTTPError as e:
            try:
                out["body"] = e.read()
            except OSError:
                out["body"] = b""
            raise
    except BaseException as e:  # handed to the caller to raise, whatever it is
        out["exc"] = e


def _send(state, questions, deadline_s, start, rec, log=True, session=_NO_ARG):
    fail = lambda reason: _fail(reason, log, session)
    key = _key()
    if not key:
        raise fail("no key")
    if not _fits(state, questions):
        raise fail("too large")
    # Body fields from docs/primitives__noul.md#Request structure; required fields per docs/api__system-one.md#OpenAPI.
    body = json.dumps({"model": MODEL, "state": state, "questions": questions}).encode()
    url = (os.environ.get("TYPESAFE_API_BASE") or DEFAULT_BASE).rstrip("/") + PATH
    attempt = 0
    while True:
        attempt += 1
        rec["attempts"] = attempt
        left = deadline_s - (CLOCK() - start)
        if left <= 0:
            raise fail("deadline")
        req = urllib.request.Request(url, data=body, method="POST", headers={
            "Authorization": "Bearer " + key, "Content-Type": "application/json"})
        # timeout=left caps each socket wait, and not the name lookup, so the call runs in a daemon thread and is
        # abandoned at the deadline. The small grace lets a socket timeout at the deadline say "timeout" first.
        out = {}
        worker = threading.Thread(target=_fetch, args=(req, left, out, rec), daemon=True)
        worker.start()
        worker.join(left + 0.05)
        if worker.is_alive():
            out["abandoned"] = True
            if "ok" in out:  # it landed between the join and the flag
                _land_late(out, rec)
            raise fail("deadline")
        err_body = out.get("body", b"")
        try:
            if "exc" in out:
                raise out["exc"]
            raw, rid = out["ok"]
        except urllib.error.HTTPError as e:
            rid = (e.headers.get("request-id") or e.headers.get("x-request-id")) if e.headers else None
            if rid:
                rec["request_id"] = rid
            if e.code in RETRY_STATUSES:
                wait = _retry_after(e.headers)
                if wait is None:
                    base = BACKOFF_S * 2 ** (attempt - 1)
                    wait = base + random.uniform(0, base / 2)  # jitter
                if CLOCK() - start + wait >= deadline_s:
                    raise fail("deadline")
                SLEEP(wait)
                continue
            if e.code == 401:
                raise fail("401")
            if e.code == 400 and _error_type(err_body) == "max_tokens_exceeded":
                raise fail("http 400 max_tokens_exceeded")
            raise fail(f"http {e.code}")
        except (socket.timeout, TimeoutError):
            raise fail("timeout")
        except urllib.error.URLError as e:
            if isinstance(e.reason, (socket.timeout, TimeoutError)):
                raise fail("timeout")
            raise fail("network")
        except (ValueError, OSError, http.client.HTTPException):  # IncompleteRead, BadStatusLine and the like
            raise fail("network")
        if rid:
            rec["request_id"] = rid
        try:
            data = json.loads(raw)
        except ValueError:
            data = None
        # docs/models.md#Current models: input tokens are billed, so a reply refused below, late ones included, still
        # counts them.
        u = _usage_of(raw)
        if u is not None:
            rec["usage"] = u
        # A reply that finished just past the deadline is too late too.
        if CLOCK() - start > deadline_s:
            raise fail("deadline")
        if data is None:
            raise fail("malformed answer")
        got = data.get("answers") if isinstance(data, dict) else None
        if not isinstance(data, dict) or not isinstance(got or {}, dict) or \
                not all(isinstance(a, dict) for a in (got or {}).values()):
            raise fail("malformed answer")
        answers = {q: _answer(a) for q, a in (got or {}).items()}
        if set(answers) != set(questions):
            raise fail("answers missing")
        rec["model"] = data.get("model")
        return {"answers": answers, "usage": dict(rec["usage"]),
                "request_id": rid or "local:" + str(uuid.uuid4()),
                "ms": int((CLOCK() - start) * 1000), "attempts": attempt}


def _retry_after(headers):
    try:
        v = headers.get("retry-after") if headers else None
        w = float(v) if v is not None else None
    except ValueError:
        return None
    # a negative or non-finite wait is no wait: the caller's own backoff applies
    return w if w is None or (math.isfinite(w) and w >= 0) else None


def ask_many(state, questions: dict, deadline_s: float, per_request: int | None = None, *,
             cutoff: dict | None = None, log: bool = True, session=_NO_ARG) -> dict:
    """Packs questions into as few requests as fit (same state in each; per_request caps questions per request) and
    asks them in turn under one deadline. Same shape as ask, answers merged, plus "calls": one record per request."""
    s = tokens(state)
    for q in questions.values():
        if s + tokens(q) > PER_QUESTION_TOKENS:
            raise _fail("too large", log, session)
    batches, cur = [], {}
    for qid, q in questions.items():
        trial = dict(cur, **{qid: q})
        if cur and (not _fits(state, trial) or (per_request and len(cur) >= per_request)):
            batches.append(cur)
            cur = {qid: q}
        else:
            cur = trial
    if cur:
        batches.append(cur)
    _commit()  # the git call sits outside this deadline
    start = CLOCK()
    out = {"answers": {}, "usage": {"input_tokens": 0, "output_tokens": 0}, "request_id": "", "ms": 0,
           "attempts": 0, "calls": []}
    ids = []
    extra = {} if log and session is _NO_ARG else {"log": log, "session": session}  # a plain caller's call is unchanged
    for b in batches:
        left = deadline_s - (CLOCK() - start)
        n = len(RUN["calls"])
        try:
            r = ask(state, b, left, cutoff=cutoff, **extra)
        finally:
            out["calls"] += RUN["calls"][n:]  # nothing when ask stopped before sending (a replay)
        out["answers"].update(r["answers"])
        for k in out["usage"]:
            out["usage"][k] += r["usage"][k]
        out["attempts"] += r["attempts"]
        ids.append(r["request_id"])
    out["request_id"] = ",".join(ids)
    out["ms"] = int((CLOCK() - start) * 1000)
    return out


# --- redaction --------------------------------------------------------------------------------
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
KEYISH = re.compile(r"\b(?:sk|pk|rk|ts|key|api)[-_][A-Za-z0-9_-]{16,}|\bBearer\s+\S+|\b(?=[A-Za-z0-9_-]*\d)(?=[A-Za-z0-9_-]*[A-Za-z])[A-Za-z0-9_-]{32,}\b")


def redact(text: str, cap: int = 2000) -> str:
    """Emails and key-shaped strings removed, then cut to cap characters."""
    return KEYISH.sub("[key]", EMAIL.sub("[email]", text))[:cap]


# --- replay and records ----------------------------------------------------------------------------------------
def request_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def replaying() -> bool:
    return bool(os.environ.get("JEV_SOURCES_JEV_REPLAY"))


_REPLAY = {}


def _replay_rows(path):
    k = (path, os.path.getmtime(path))
    if k not in _REPLAY:
        with open(path, encoding="utf-8") as f:
            _REPLAY[k] = [json.loads(l) for l in f if l.strip()]
    return _REPLAY[k]


def replay_value(request_text: str, section, question: str):
    """The recorded Noul, or a Choice's probabilities, for (request, section, question). A record with no request key
    (December's one-row files) matches any request. Raises ReplayMissing when nothing matches."""
    path = os.environ["JEV_SOURCES_JEV_REPLAY"]
    h = request_hash(request_text)
    for r in _replay_rows(path):
        if r.get("section") == section and r.get("question") == question and r.get("request", h) == h:
            return r["noul"] if "noul" in r else r["probabilities"]
    raise ReplayMissing(f"no replay record for section {section!r}, question {question!r} in {path}")


def write_record(request_text: str, section, question: str, *, noul=None, probabilities=None):
    """Appends one answer to the file JEV_SOURCES_JEV_RECORDS names (nothing when unset); the request is the sha256
    of the routed question text before redaction. A write failure (a missing folder, a full disk) raises into the
    lookup on purpose: a run that cannot record its answers should stop, as a missing replay record does."""
    path = os.environ.get("JEV_SOURCES_JEV_RECORDS")
    if not path:
        return
    row = {"request": request_hash(request_text), "section": section, "question": question}
    if probabilities is not None:
        row["probabilities"] = probabilities
    else:
        row["noul"] = noul
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(row) + "\n")


# --- freeze_hash -----------------------------------------------------------------------------------------------
def _part_module(part):
    name = PART_MODULES[part]
    if name in sys.modules:
        return sys.modules[name]
    if name == "hook_rules":
        spec = importlib.util.spec_from_file_location("hook_rules", HOOK_RULES_PATH)
        m = importlib.util.module_from_spec(spec)
        sys.modules["hook_rules"] = m
        spec.loader.exec_module(m)
        return m
    return importlib.import_module(name)


def _canon(x) -> str:
    return json.dumps(x, sort_keys=True, separators=(",", ":"))


def _free_rule_data(part):
    if part == "examples":
        with open(BANK_PATH, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()
    if part == "topics":
        with open(TOPICS_PATH, encoding="utf-8") as f:
            topics = json.load(f)["topics"]
        hand = {t["name"]: t["match"] if "match" in t else t["match_of"]
                for t in topics if "(page:" not in t["name"]}  # generated names end "(page: <path>)"
        return hashlib.sha256(_canon(hand).encode()).hexdigest()
    return None


def freeze_hash(part: str, settings: dict, cutoffs: dict) -> str:
    """sha256 of canonical JSON of the model, the switch, the part's question templates and state keys for these
    settings, the part's own cutoff slots, and its free-rule data. A missing slot raises KeyError."""
    M = _part_module(part)
    slots = CUTOFF_SLOTS[part]
    if PART_MODULES[part] == "hook_rules":
        cut = {h: {s: cutoffs[h][s] for s in slots} for h in HOOKS}
    else:
        cut = {s: cutoffs[s] for s in slots}
    return hashlib.sha256(_canon({
        "model": MODEL, "switch": part, "questions": M.questions(part, settings),
        "state_keys": sorted(M.state_keys(part, settings)), "cutoffs": cut, "data": _free_rule_data(part),
    }).encode()).hexdigest()
