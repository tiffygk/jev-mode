"""The built hook rules (intent-docs and intent-router, and the free rule examples). Each rule
runs only where its hook's base fires (prompt hook: skip_mentions, hook_cutoffs.json's intent_base; dispatch hook: where
the shipped check refuses), reads its cutoffs and settings from hooks/hook_cutoffs.json, and on any Jev failure (examples: a missing meaning model) gives the shipped rule's answer. Every test talks to a local stub through TYPESAFE_API_BASE or
replaces the rule's function; none calls Jev. Messages are invented, each the kind a user really sends."""
import json, os, shutil, subprocess, sys, tempfile, time
import pytest

CODE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HOOKS = os.path.join(CODE, "hooks")
sys.path.insert(0, HOOKS)
sys.path.insert(0, os.path.join(CODE, "scripts"))
import firing  # noqa: E402
from test_jev_client import Stub, FAKE_KEY  # noqa: E402

CUTOFFS = os.path.join(HOOKS, "hook_cutoffs.json")
CASES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "firing_cases.json")
JEV_RULES = ("intent-docs", "intent-router")  # the built rules that ask Jev
FREE_RULES = ("examples",)  # the built free rule: it asks Jev nothing
ALL_RULES = JEV_RULES + FREE_RULES

BUILD = "Wire Jev into the comment moderation queue so rude comments get held."
HOW = "How does Jev count input tokens when several questions share one state?"
CHORE = "Rename jev_scratch.py to scratch_jev.py and commit it."
# a brief the shipped check refuses (it mentions Jev, no source block) that the free rule's meaning model finds only a
# mention: a request for a results summary
QUIET_BRIEF = "The Jev eval run finished overnight; summarize which cases changed since last week."
BRIEF = "Review how Jev handles the rate limit and 429 retries in our ticket triage worker."


def built_rules():
    """Every rule the build ships beside the shipped one: the Jev rules and the free rules firing.py lists."""
    return tuple(firing.INTENT_RULES) + tuple(firing.HOOK_RULES)


def load():
    with open(CUTOFFS, encoding="utf-8") as f:
        return json.load(f)


def H():
    import hook_rules
    return hook_rules


def jc():
    import jev_client
    return jev_client


@pytest.fixture
def stub(monkeypatch):
    s = Stub()
    monkeypatch.setenv("TYPESAFE_API_BASE", s.url)
    monkeypatch.setenv("TYPESAFE_API_KEY", FAKE_KEY)
    for v in ("JEV_HOOK_CUTOFF", "JEV_INTENT_BASE", "JEV_HOOK_ARMS", "JEV_SOURCES_JEV_REPLAY", "JEV_SOURCES_SETUP",
              "JEV_FIRE_RULE", "JEV_DISPATCH_RULE"):
        monkeypatch.delenv(v, raising=False)
    sys.modules.pop("jev_client", None)  # the client reads the key once per import
    yield s
    s.server.shutdown()
    s.server.server_close()
    sys.modules.pop("jev_client", None)


def reply(**vals):
    """A stub reply: floats become Noul answers, dicts Choice answers ({"choice": x, "probabilities": {...}})."""
    out = {k: {"type": "noul", "noul": v} if isinstance(v, float) else {"type": "choice", **v} for k, v in vals.items()}
    return (200, {}, {"model": "jev-1.14.0", "answers": out, "usage": {"input_tokens": 5, "output_tokens": 1}})


def area_ids():
    return list(json.load(open(os.path.join(HOOKS, "docs_areas.json")))["areas"])


def answers_for(rule, yes):
    """A full reply for the rule's questions: every Noul at 0.95 (yes) or 0.05, the Choice sure of its first area."""
    v = 0.95 if yes else 0.05
    if rule in FREE_RULES or rule == "intent-docs":  # a free rule asks nothing; this reply is never read
        return reply(intent_docs=v)
    first = area_ids()[0]
    return reply(area={"choice": first, "probabilities": {first: 0.95}}, docs_needed=v, intent_build=v, intent_how=v)


def run_raw(hook, payload, **env):
    """The hook as Claude Code runs it, in a fresh process: its stdout and stderr as text."""
    return run_logged(hook, payload, **env)[:2]


def run_logged(hook, payload, **env):
    """run_raw with the usage log on in a temporary folder: (stdout, stderr, the reasons of the jev_fallback lines the
    client logged), so a test can tell a rule that ran and fell back from one that never ran."""
    tmp = tempfile.mkdtemp()
    try:
        e = {**os.environ, "JEV_SOURCES_DATA": tmp, "JEV_HOOK_LOG_DIR": tmp, "JEV_LOG": "on", "JEV_CHECK": "off", **env}
        r = subprocess.run([sys.executable, os.path.join(HOOKS, hook)], input=json.dumps(payload), capture_output=True,
                           text=True, env=e)
        log = os.path.join(tmp, "logs", "jev_fallback.jsonl")
        reasons = [json.loads(x)["reason"] for x in open(log, encoding="utf-8")] if os.path.exists(log) else []
        return r.stdout, r.stderr, reasons
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def prompt(msg, sid):
    return {"prompt": msg, "session_id": sid}


def brief(text):
    return {"session_id": "d1", "tool_input": {"description": "triage worker review", "prompt": text}}


def file_copy(tmp_path, monkeypatch, change=None):
    """A temporary copy of hook_cutoffs.json, changed by change(data), that firing reads in place of the real one."""
    d = load()
    if change:
        change(d)
    p = tmp_path / "hook_cutoffs.json"
    p.write_text(json.dumps(d))
    monkeypatch.setattr(firing, "CUTOFFS_PATH", str(p))
    return d


# --- the general tests (every built rule) ------------------------------------------------------------------------
def test_rule_freeze_hash():
    """Each built rule's freeze_hash, recomputed from the built code and hook_cutoffs.json, equals its stored value."""
    d = load()
    if "freeze_hash" not in d:
        pytest.skip("hook_cutoffs.json has no freeze_hash map yet (the freeze step writes it)")
    for rule in built_rules():
        assert rule in d["freeze_hash"], f"{rule} is built but has no freeze_hash"
        assert jc().freeze_hash(rule, d["settings"][rule], d["cutoffs"][rule]) == d["freeze_hash"][rule], rule


@pytest.mark.parametrize("rule", JEV_RULES)
def test_request_built_from_file_settings(stub, monkeypatch, tmp_path, rule):
    """The request a rule sends is the templates and state keys hook_rules gives for the settings in
    hook_cutoffs.json, filled with the message; a changed settings entry changes what is sent."""
    d = load()
    stub.script.append(answers_for(rule, True))
    firing.decide(BUILD, rule)
    sent = stub.seen[-1]["body"]
    assert sent["questions"] == H().questions(rule, d["settings"][rule])
    assert sorted(sent["state"]) == sorted(H().state_keys(rule, d["settings"][rule]))
    assert sent["state"]["message"] == jc().redact(BUILD)

    seen = []
    real = H().questions
    monkeypatch.setattr(H(), "questions", lambda part, settings: seen.append(settings) or real(part, settings))
    arms = ["areas-boundaries", "intent-no-criteria"]
    file_copy(tmp_path, monkeypatch, lambda x: x["settings"][rule].update(arms=arms))
    stub.script.append(answers_for(rule, True))
    firing.decide(BUILD, rule)
    assert seen and seen[-1]["arms"] == arms  # the rule passed the file's settings, not its own
    changed = stub.seen[-1]["body"]["questions"]
    assert changed == real(rule, {"arms": arms})
    if rule == "intent-router":  # intent-docs has no tuned setting that moves its one question
        assert changed != sent["questions"]


def test_rule_fires_only_where_skip_mentions_fires(stub, monkeypatch):
    """Prompt hook, over every firing case: a rule never fires where skip_mentions is quiet (and asks Jev nothing there), and with
    every answer a clear yes it fires exactly where skip_mentions does; with every answer a clear no it never fires."""
    cases = json.load(open(CASES, encoding="utf-8"))
    for rule in JEV_RULES:
        for yes in (True, False):
            stub.always = answers_for(rule, yes)
            for c in cases:
                base = firing.decide(c["prompt"], "skip_mentions")[0]
                n = len(stub.seen)
                got = firing.decide(c["prompt"], rule)[0]
                assert got == (base and yes), (rule, yes, c["prompt"])
                assert (len(stub.seen) > n) == base, (rule, c["prompt"])
    asked = len(stub.seen)
    for value in (1.0, -1.0):  # the free rule: a value far over or far under its cutoffs, on every case
        monkeypatch.setattr(H(), "examples", lambda t, v=value: v)
        for c in cases:
            base = firing.decide(c["prompt"], "skip_mentions")[0]
            assert firing.decide(c["prompt"], "examples")[0] == (base and value > 0), (value, c["prompt"])
    assert len(stub.seen) == asked  # the free rule asks Jev nothing


@pytest.mark.parametrize("hook,payload,var", [
    ("jev-prompt-reminder.py", prompt(BUILD, "u1"), "JEV_FIRE_RULE"),
    ("jev-prompt-reminder.py", prompt(CHORE, "u2"), "JEV_FIRE_RULE"),
    ("jev-dispatch-check.py", brief(BRIEF), "JEV_DISPATCH_RULE")])
def test_rule_unset_is_shipped_rule(stub, hook, payload, var):
    """With no rule set, each hook gives the shipped answer (skip_mentions on the prompt hook, no filter on the
    dispatch check) and asks Jev nothing, though the stub would answer."""
    stub.always = answers_for("intent-docs", False)
    unset = run_raw(hook, payload)
    if var == "JEV_FIRE_RULE":
        assert unset == run_raw(hook, payload, JEV_FIRE_RULE="skip_mentions")
    else:  # the shipped dispatch check refuses a Jev brief with no JEV-SOURCES line
        assert json.loads(unset[0])["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert stub.seen == []
    if payload.get("prompt") != CHORE:  # the stub is reachable: a rule that is set does ask it
        assert run_raw(hook, payload, **{var: "intent-docs"}) != unset
        assert len(stub.seen) == 1


def test_intent_base_read_from_hook_cutoffs_json(stub, monkeypatch, tmp_path):
    """The base rule a Jev rule runs behind on the prompt hook is hook_cutoffs.json's intent_base; it must name a rule that asks Jev
    nothing."""
    note = "message from the billing session: the Jev fix is merged"  # skip_mentions is quiet, current fires
    assert load()["intent_base"] == "skip_mentions"
    assert firing.decide(note, "intent-docs")[:2] == (False, "relayed_note") and stub.seen == []
    file_copy(tmp_path, monkeypatch, lambda x: x.update(intent_base="current"))
    stub.script.append(reply(intent_docs=0.9))
    assert firing.decide(note, "intent-docs")[0] is True and len(stub.seen) == 1
    file_copy(tmp_path, monkeypatch, lambda x: x.update(intent_base="intent-router"))
    with pytest.raises(ValueError):
        firing.decide(note, "intent-docs")


@pytest.mark.parametrize("rule", JEV_RULES)
def test_cutoff_read_from_hook_cutoffs_json(stub, monkeypatch, tmp_path, rule):
    """Each rule's cutoff is its own per-hook entry in hook_cutoffs.json; JEV_HOOK_CUTOFF changes nothing; a missing
    slot raises KeyError, never a default."""
    slot = "intent_docs" if rule == "intent-docs" else "router_companion"
    d = load()
    lo, hi = d["cutoffs"][rule]["prompt"][slot], d["cutoffs"][rule]["dispatch"][slot]
    assert lo < hi
    mid = (lo + hi) / 2
    first = area_ids()[0]
    ans = reply(intent_docs=mid) if rule == "intent-docs" else \
        reply(area={"choice": first, "probabilities": {first: 0.9}}, docs_needed=mid, intent_build=0.0, intent_how=0.0)
    monkeypatch.setenv("JEV_HOOK_CUTOFF", json.dumps({slot: 0.99}))
    stub.script.append(ans)
    assert firing.decide(BUILD, rule)[0] is True
    stub.script.append(ans)
    assert firing.decide(BUILD, rule, hook="dispatch")[:2] == (False, slot + "_below")
    file_copy(tmp_path, monkeypatch, lambda x: x["cutoffs"][rule]["prompt"].update({slot: mid + 0.01}))
    stub.script.append(ans)
    assert firing.decide(BUILD, rule)[0] is False
    # every slot CUTOFF_SLOTS names for the rule is read before the request, the router's intent slots included
    for gone in (slot, "intent_build") if rule == "intent-router" else (slot,):
        file_copy(tmp_path, monkeypatch, lambda x: x["cutoffs"][rule]["prompt"].pop(gone))
        n = len(stub.seen)
        with pytest.raises(KeyError):
            firing.decide(BUILD, rule)
        assert len(stub.seen) == n, gone  # no request before the cutoffs are known
    # a slot left empty by a hand edit is not a number: it raises before the request too
    file_copy(tmp_path, monkeypatch, lambda x: x["cutoffs"][rule]["prompt"].update({slot: None}))
    n = len(stub.seen)
    with pytest.raises(TypeError):
        firing.decide(BUILD, rule)
    assert len(stub.seen) == n


@pytest.mark.parametrize("rule", ALL_RULES)
def test_dispatch_rule_filters_only_refusals(stub, rule):
    """The dispatch rule only ever turns a refusal into an allow: a brief today's check allows stays allowed with no
    Jev call; a refused brief is allowed when the rule is quiet and still refused when it fires."""
    if rule == "examples":
        need_meaning_model()
    allowed = ["Proofread the onboarding email for typos; it mentions Jev once.\nNO-JEV-CLAIMS: copy edit only",
               "Fix the flaky date parser test in utils/dates.py.",
               "Move the Jev retry helpers into lib/ and commit the change.",
               "JEV-SOURCES: run jev.py first.\nReview how Jev handles the rate limit in our triage worker."]
    stub.always = answers_for(rule, True)
    for text in allowed:
        assert run_raw("jev-dispatch-check.py", brief(text), JEV_DISPATCH_RULE=rule)[0] == ""
    assert stub.seen == []
    stub.always = answers_for(rule, False)
    quiet = run_raw("jev-dispatch-check.py", brief(QUIET_BRIEF if rule in FREE_RULES else BRIEF), JEV_DISPATCH_RULE=rule,
                    **model_env())
    assert quiet[0] == ""
    assert len(stub.seen) == (0 if rule in FREE_RULES else 1)
    stub.always = answers_for(rule, True)
    out = json.loads(run_raw("jev-dispatch-check.py", brief(BRIEF), JEV_DISPATCH_RULE=rule, **model_env())[0])
    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"


def need_meaning_model():
    """The examples rule needs numpy and the local meaning model; without them it gives the shipped answer (as on GitHub)."""
    pytest.importorskip("numpy")
    import paths
    if not os.path.isdir(os.path.join(paths.DATA, "models")):
        pytest.skip("the examples rule needs the local meaning model")


def model_env():
    """The hooks run with a temporary data folder (for their log), so point them at the meaning model in the real one."""
    import paths
    return {"HF_HOME": os.path.join(paths.DATA, "models")}


def is_deny(out):
    return json.loads(out)["hookSpecificOutput"]["permissionDecision"] == "deny"


@pytest.mark.parametrize("rule", JEV_RULES)
def test_unknown_setup_keeps_shipped_answer(stub, rule):
    """A mistyped JEV_SOURCES_SETUP makes the client stop the process (SystemExit); with a rule set, the dispatch
    check still refuses and the prompt hook still gives today's reminder, each logging one fallback line."""
    stub.always = answers_for(rule, False)
    out, err, why = run_logged("jev-dispatch-check.py", brief(BRIEF), JEV_DISPATCH_RULE=rule, JEV_SOURCES_SETUP="bogus")
    assert is_deny(out) and fallback_ok(err)
    assert why == ["rule fault: SystemExit"]
    out, err, why = run_logged("jev-prompt-reminder.py", prompt(BUILD, "s1"), JEV_FIRE_RULE=rule,
                               JEV_SOURCES_SETUP="bogus")
    assert out and out == run_raw("jev-prompt-reminder.py", prompt(BUILD, "s1"))[0] and fallback_ok(err)
    assert why == ["rule fault: SystemExit"]
    assert stub.seen == []


def run_in_process(hook, payload, monkeypatch, capsys, tmp_path, log="on"):
    """The hook's main() in this process, so firing.CUTOFFS_PATH can point at a damaged copy: (stdout, the reasons of
    the jev_fallback lines logged)."""
    import importlib.util, io
    data = tmp_path / "data"
    monkeypatch.setenv("JEV_SOURCES_DATA", str(data))
    monkeypatch.setenv("JEV_HOOK_LOG_DIR", str(tmp_path))
    monkeypatch.setenv("JEV_LOG", log)
    monkeypatch.setenv("JEV_CHECK", "off")
    spec = importlib.util.spec_from_file_location(hook.replace("-", "_")[:-3], os.path.join(HOOKS, hook))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    capsys.readouterr()
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(payload)))
    assert mod.main() == 0
    log = data / "logs" / "jev_fallback.jsonl"
    reasons = [json.loads(x)["reason"] for x in log.read_text().splitlines()] if log.exists() else []
    if log.exists():
        log.unlink()
    return capsys.readouterr().out, reasons


@pytest.mark.parametrize("rule", ALL_RULES)
def test_rule_fault_keeps_shipped_answer(stub, monkeypatch, capsys, tmp_path, rule):
    """A fault inside the rule (here a cutoffs file cut short mid-write) keeps today's answer on both hooks and logs
    one line: the dispatch check still refuses, the prompt hook gives the shipped rule's reminder."""
    stub.always = answers_for(rule, False)
    today, why = run_in_process("jev-prompt-reminder.py", prompt(BUILD, "p1"), monkeypatch, capsys, tmp_path)
    assert today and why == []
    broken = tmp_path / "hook_cutoffs.json"
    broken.write_text(open(CUTOFFS, encoding="utf-8").read()[:200])
    monkeypatch.setattr(firing, "CUTOFFS_PATH", str(broken))
    monkeypatch.setenv("JEV_DISPATCH_RULE", rule)
    out, why = run_in_process("jev-dispatch-check.py", brief(BRIEF), monkeypatch, capsys, tmp_path)
    assert is_deny(out) and why == ["rule fault: JSONDecodeError"]
    monkeypatch.setenv("JEV_FIRE_RULE", rule)
    out, why = run_in_process("jev-prompt-reminder.py", prompt(BUILD, "p2"), monkeypatch, capsys, tmp_path)
    assert out == today and why == ["rule fault: JSONDecodeError"]
    assert stub.seen == []


def test_fit_on_names_step_and_fixed_slots():
    """Every built rule's fit_on entry names, for each hook and each slot CUTOFF_SLOTS lists, the fitting step and
    results file its cutoff came from, and says whether the slot was swept or set (fixed); a fixed slot names no rows."""
    d = load()
    for rule in d["cutoffs"]:
        for hook in ("prompt", "dispatch"):
            fit = d["fit_on"][rule][hook]
            assert set(fit) == set(jc().CUTOFF_SLOTS[rule]), (rule, hook)
            for slot, e in fit.items():
                assert "development tuning sweep (" in e["from"], (rule, hook, slot)
                assert isinstance(e["fixed"], bool), (rule, hook, slot)
                assert ("n" in e) != e["fixed"], (rule, hook, slot)
    for hook in ("prompt", "dispatch"):  # router_top was set to 0.5, never swept
        assert d["fit_on"]["intent-router"][hook]["router_top"]["fixed"] is True


def test_fit_on_says_which_picks_were_the_fallback():
    """The intent sweep found no candidate meeting every tuning limit on the prompt hook, so its pick there (copied to
    the router's intent_build and intent_how) was the fallback; the file says so on those two entries and no other."""
    d = load()
    fallback = {(r, h, s) for r in d["fit_on"] for h in d["fit_on"][r] for s, e in d["fit_on"][r][h].items()
                if e.get("fallback")}
    assert fallback == {("intent-router", "prompt", "intent_build"), ("intent-router", "prompt", "intent_how")}
    for r, h, s in fallback:
        assert "no candidate met every tuning limit" in d["fit_on"][r][h][s]["from"]


# --- the intent rules ------------------------------------------------------------------------------------------------
def fallback_ok(stderr):
    """At most the one fallback log line on stderr."""
    return len(stderr.strip().splitlines()) <= 1


@pytest.mark.parametrize("rule", JEV_RULES)
def test_intent_rule_without_key_is_shipped_rule(stub, rule):
    for i, msg in enumerate((BUILD, HOW)):
        out, err, why = run_logged("jev-prompt-reminder.py", prompt(msg, f"k{i}"), JEV_FIRE_RULE=rule,
                                   TYPESAFE_API_KEY="")
        assert out == run_raw("jev-prompt-reminder.py", prompt(msg, f"k{i}"), TYPESAFE_API_KEY="")[0]
        assert out and fallback_ok(err)
        assert why == ["no key"]  # the rule ran and fell back; it was not skipped
    assert stub.seen == []


@pytest.mark.parametrize("rule", JEV_RULES)
def test_intent_rule_on_401_is_shipped_rule(stub, rule):
    stub.always = (401, {}, {"error": {"type": "authentication_error"}})
    for i, msg in enumerate((BUILD, HOW)):
        out, err = run_raw("jev-prompt-reminder.py", prompt(msg, f"a{i}"), JEV_FIRE_RULE=rule)
        assert out == run_raw("jev-prompt-reminder.py", prompt(msg, f"a{i}"))[0]
        assert out and fallback_ok(err)
    assert len(stub.seen) == 2


@pytest.mark.parametrize("rule", JEV_RULES)
def test_intent_rule_within_1_2_s_deadline(stub, rule):
    stub.delay = 4.0  # Jev hangs
    t = time.monotonic()
    got = firing.decide(BUILD, rule)
    assert time.monotonic() - t <= 1.5
    assert got == firing.decide(BUILD, "skip_mentions")
    assert len(stub.seen) == 1


@pytest.mark.parametrize("rule", JEV_RULES)
def test_intent_sends_redacted_message_only(stub, rule):
    msg = ("Add a Jev check to the refund form so empty reasons are sent back; mail the result to ana.k@example.com, "
           "the staging key is sk_" "live_51HxYzAbCdEfGhIjKlMn.")
    stub.script.append(answers_for(rule, True))
    firing.decide(msg, rule)
    state = stub.seen[0]["body"]["state"]
    assert state == {"message": jc().redact(msg)}
    assert "ana.k@example.com" not in state["message"] and "sk_" "live_51HxYzAbCdEfGhIjKlMn" not in state["message"]


@pytest.mark.parametrize("rule", JEV_RULES)
def test_intent_missing_answer_is_shipped_rule(stub, rule):
    first = area_ids()[0]
    short = reply(intent_build=0.9) if rule == "intent-docs" else reply(docs_needed=0.9, intent_build=0.9, intent_how=0.9)
    no_value = (200, {}, {"answers": {q: {"type": "noul"} for q in H().questions(rule, {})}})
    if rule == "intent-router":
        no_value[2]["answers"]["area"] = {"type": "choice", "choice": first, "probabilities": {first: 0.9}}
    for bad in (short, no_value):
        for msg in (BUILD, HOW):
            stub.script.append(bad)
            assert firing.decide(msg, rule) == firing.decide(msg, "skip_mentions")
            assert firing.DETAIL == {}


def test_router_fires_on_companion_alone(stub):
    first = area_ids()[0]
    stub.script.append(reply(area={"choice": first, "probabilities": {first: 0.2}}, docs_needed=0.8,
                             intent_build=0.0, intent_how=0.0))
    assert firing.decide(HOW, "intent-router")[0] is True
    stub.script.append(reply(area={"choice": first, "probabilities": {first: 0.99}}, docs_needed=0.1,
                             intent_build=0.99, intent_how=0.99))
    assert firing.decide(BUILD, "intent-router")[:2] == (False, "router_companion_below")


def test_router_names_area_only_over_top_cutoff(stub):
    top = load()["cutoffs"]["intent-router"]["prompt"]["router_top"]
    area = "primitives"
    over = reply(area={"choice": area, "probabilities": {area: top, "api": 1 - top}}, docs_needed=0.9,
                 intent_build=0.9, intent_how=0.1)
    under = reply(area={"choice": area, "probabilities": {area: top - 0.01, "api": 1.01 - top}}, docs_needed=0.9,
                  intent_build=0.9, intent_how=0.1)
    stub.script.append(over)
    ctx = json.loads(run_raw("jev-prompt-reminder.py", prompt(BUILD, "r1"), JEV_FIRE_RULE="intent-router")[0])
    assert "The docs area to start from is `primitives`." in ctx["hookSpecificOutput"]["additionalContext"]
    stub.script.append(under)
    ctx = json.loads(run_raw("jev-prompt-reminder.py", prompt(BUILD, "r2"), JEV_FIRE_RULE="intent-router")[0])
    assert "docs area" not in ctx["hookSpecificOutput"]["additionalContext"]
    assert len(stub.seen) == 2


@pytest.mark.parametrize("rule", JEV_RULES)
@pytest.mark.parametrize("fault", ["no key", "401", "deadline"])
def test_router_and_dispatch_fall_back_on_no_key_401_deadline(stub, rule, fault):
    """On each fault the dispatch check keeps today's refusal, and the prompt hook today's reminder."""
    env = {"JEV_DISPATCH_RULE": rule, "JEV_FIRE_RULE": rule}
    if fault == "no key":
        env["TYPESAFE_API_KEY"] = ""
    elif fault == "401":
        stub.always = (401, {}, {"error": {"type": "authentication_error"}})
    else:
        stub.delay = 4.0
    out, err, why = run_logged("jev-dispatch-check.py", brief(BRIEF), **env)
    assert json.loads(out)["hookSpecificOutput"]["permissionDecision"] == "deny" and fallback_ok(err)
    assert len(why) == 1  # the rule ran and fell back; it was not skipped
    out, err, why = run_logged("jev-prompt-reminder.py", prompt(BRIEF, "f1"), **env)
    assert out == run_raw("jev-prompt-reminder.py", prompt(BRIEF, "f1"), TYPESAFE_API_KEY="")[0] and fallback_ok(err)
    assert len(why) == 1
    # the stub serves one request at a time, so on the deadline fault the second may still be waiting
    assert len(stub.seen) == 0 if fault == "no key" else len(stub.seen) >= 1


# --- the free rule: examples ------------------------------------------------------------------------------------
def _bank_stub(monkeypatch, needs_vec, mention_vec, msg_vec):
    import numpy as np
    monkeypatch.setattr(H(), "_bank", lambda: {"needs_docs": ["n1", "n2"], "mentions_only": ["m1", "m2"]})
    monkeypatch.setattr(H(), "_cache", {})
    monkeypatch.setattr(H(), "_embed", lambda texts: np.array(
        [needs_vec if t.startswith("n") else mention_vec if t.startswith("m") else msg_vec for t in texts],
        dtype=np.float32))


def test_examples_value_is_nearer_needs_minus_nearer_mentions(monkeypatch):
    pytest.importorskip("numpy")
    _bank_stub(monkeypatch, [1, 0], [0, 1], [1, 0])
    assert H().examples("q") == pytest.approx(1.0)
    _bank_stub(monkeypatch, [1, 0], [0, 1], [0, 1])
    assert H().examples("q") == pytest.approx(-1.0)


def test_examples_scores_a_docs_question_over_a_status_mention():
    """With the real bank and meaning model: a question about how Jev works scores above a message that only
    mentions Jev, and the bank is the file the freeze hash covers (60 and 60 examples)."""
    need_meaning_model()
    bank = json.load(open(os.path.join(HOOKS, "example_bank.json"), encoding="utf-8"))
    assert len(bank["needs_docs"]) == 60 and len(bank["mentions_only"]) == 60
    assert H().examples(HOW) > H().examples(QUIET_BRIEF)


def test_examples_asks_jev_nothing_and_has_no_request():
    """A free rule has no questions and no state, whatever its settings entry holds."""
    d = load()
    assert d["settings"]["examples"] == {"arms": []}
    assert H().questions("examples", d["settings"]["examples"]) == {}
    assert H().state_keys("examples", d["settings"]["examples"]) == []


def test_examples_rule_runs_on_both_hooks(stub):
    """The prompt hook and the dispatch check each run it with no key and no stub traffic: the docs question keeps its
    reminder, a results summary request is quiet, and a refused brief about one is allowed."""
    need_meaning_model()
    out = json.loads(run_raw("jev-prompt-reminder.py", prompt(HOW, "e1"), JEV_FIRE_RULE="examples", TYPESAFE_API_KEY="",
                             **model_env())[0])
    assert "jev-sources" in out["hookSpecificOutput"]["additionalContext"]
    assert run_raw("jev-prompt-reminder.py", prompt(QUIET_BRIEF, "e2"))[0] != ""  # the shipped rule fires on it
    assert run_raw("jev-prompt-reminder.py", prompt(QUIET_BRIEF, "e3"), JEV_FIRE_RULE="examples",
                   **model_env())[0] == ""
    assert is_deny(run_raw("jev-dispatch-check.py", brief(QUIET_BRIEF))[0])  # the shipped check refuses it
    assert run_raw("jev-dispatch-check.py", brief(QUIET_BRIEF), JEV_DISPATCH_RULE="examples",
                   **model_env())[0] == ""
    assert is_deny(run_raw("jev-dispatch-check.py", brief(BRIEF), JEV_DISPATCH_RULE="examples", **model_env())[0])
    assert stub.seen == []


def test_examples_cutoff_read_from_hook_cutoffs_json(monkeypatch, tmp_path):
    """The cutoff is the rule's own per-hook entry in hook_cutoffs.json (prompt and dispatch differ);
    JEV_HOOK_CUTOFF changes nothing; a missing slot raises KeyError, never a default."""
    d = load()
    lo, hi = d["cutoffs"]["examples"]["prompt"]["examples"], d["cutoffs"]["examples"]["dispatch"]["examples"]
    assert lo < hi
    monkeypatch.setattr(H(), "examples", lambda t: (lo + hi) / 2)
    monkeypatch.setenv("JEV_HOOK_CUTOFF", json.dumps({"examples": 0.99}))
    assert firing.decide(HOW, "examples")[0] is True
    assert firing.decide(HOW, "examples", hook="dispatch")[:2] == (False, "examples_below")
    file_copy(tmp_path, monkeypatch, lambda x: x["cutoffs"]["examples"]["prompt"].update({"examples": hi + 0.01}))
    assert firing.decide(HOW, "examples")[:2] == (False, "examples_below")
    file_copy(tmp_path, monkeypatch, lambda x: x["cutoffs"]["examples"]["prompt"].pop("examples"))
    with pytest.raises(KeyError):
        firing.decide(HOW, "examples")


def test_meaning_model_missing_is_shipped_rule(monkeypatch):
    """With no meaning model (or no bank), examples fires wherever skip_mentions fires: the shipped answer."""
    def gone(texts):
        raise OSError("model not installed")
    monkeypatch.setattr(H(), "_cache", {})
    monkeypatch.setattr(H(), "_embed", gone)
    assert H().examples(HOW) == 1.0
    for c in json.load(open(CASES, encoding="utf-8")):
        assert firing.decide(c["prompt"], "examples") == firing.decide(c["prompt"], "skip_mentions"), c["prompt"]
    monkeypatch.setattr(H(), "BANK_PATH", os.path.join(HOOKS, "no_such_bank.json"))
    assert H().examples(HOW) == 1.0


def test_install_hooks_names_the_switches_and_every_built_rule():
    """hooks/install-hooks.md names JEV_FIRE_RULE and JEV_DISPATCH_RULE, each with every built rule as a value."""
    text = open(os.path.join(HOOKS, "install-hooks.md"), encoding="utf-8").read()
    for var in ("JEV_FIRE_RULE", "JEV_DISPATCH_RULE"):
        lines = [l for l in text.splitlines() if var in l and all(f"`{r}`" in l for r in built_rules())]
        assert lines, f"no line names {var} with every built rule"


@pytest.mark.parametrize("rule", JEV_RULES)
def test_rule_set_logs_keep_the_hooks_privacy(stub, tmp_path, rule):
    """With a Jev rule set and no key (the rule falls back and the client logs one line), the log folders are still
    owner-only, even every folder made above a new data folder, and a hook call with no session id logs nothing."""
    data = tmp_path / "a" / "b" / "data"
    env = dict(JEV_LOG="on", JEV_CHECK="off", JEV_SOURCES_DATA=str(data), TYPESAFE_API_KEY="", JEV_FIRE_RULE=rule,
               JEV_DISPATCH_RULE=rule)

    def go(hook, payload):
        e = {**os.environ, **env}
        r = subprocess.run([sys.executable, os.path.join(HOOKS, hook)], input=json.dumps(payload), capture_output=True,
                           text=True, env=e)
        assert r.returncode == 0 and r.stdout
    go("jev-prompt-reminder.py", {"prompt": BUILD})  # no session id
    go("jev-dispatch-check.py", {"tool_input": {"prompt": BRIEF}})
    assert not (tmp_path / "a").exists()
    go("jev-prompt-reminder.py", prompt(BUILD, "o1"))
    for d in (tmp_path / "a", tmp_path / "a" / "b", data, data / "logs"):
        assert oct(os.stat(d).st_mode & 0o777) == "0o700", d
    assert (data / "logs" / "jev_fallback.jsonl").exists()


# --- fix round 1: on the dispatch hook every built rule judges what the shipped check refuses -------------------------
PROBES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "firing_probes_4_8.json")
SLOT = {"intent-docs": "intent_docs", "intent-router": "router_companion", "examples": "examples"}


def dispatch_probes():
    return [p for p in json.load(open(PROBES, encoding="utf-8"))["probes"] if p["hook"] == "dispatch"]


def act_build_10():
    """test_hooks.py's dispatch probe act-build-10 (the 11th dispatch probe): a request to change Jev code, worded as
    this session's own notes, which the shipped check refuses and skip_mentions reads as a relayed note."""
    p = dispatch_probes()[10]
    assert (p["expect"], p["kind"]) == ("act", "build")
    return p["text"]


def set_value(monkeypatch, rule, v):
    """Every built rule's value for any message is v, with no Jev call and no meaning model."""
    if rule == "examples":
        monkeypatch.setattr(H(), "examples", lambda t: v)
    elif rule == "intent-docs":
        monkeypatch.setattr(H(), "intent_docs", lambda t, s, deadline_s=None: {"intent_docs": v})
    else:
        first = area_ids()[0]
        monkeypatch.setattr(H(), "intent_router", lambda t, s, deadline_s=None: {
            "companion": v, "area": first, "top": 0.9, "intent_build": v, "intent_how": v})


def shipped_dispatch(monkeypatch, capsys, tmp_path):
    """The dispatch check's main() with no rule set, in this process: refuses(text) is True when it denies."""
    monkeypatch.delenv("JEV_DISPATCH_RULE", raising=False)

    def refuses(text):
        out, _ = run_in_process("jev-dispatch-check.py", brief(text), monkeypatch, capsys, tmp_path)
        return bool(out) and is_deny(out)
    return refuses


@pytest.mark.parametrize("rule", ALL_RULES)
def test_dispatch_rule_judges_a_refused_brief_skip_mentions_misses(monkeypatch, capsys, tmp_path, rule):
    """act-build-10: the shipped dispatch check refuses it and skip_mentions misses it, so with each built rule set the
    rule's value decides: refused when it clears the rule's dispatch cutoff, let through when it does not. Values are
    stubbed and no key is set."""
    monkeypatch.delenv("TYPESAFE_API_KEY", raising=False)
    text = act_build_10()
    assert shipped_dispatch(monkeypatch, capsys, tmp_path)(text) is True
    assert firing.decide(text, "skip_mentions")[0] is False
    cut = load()["cutoffs"][rule]["dispatch"][SLOT[rule]]
    monkeypatch.setenv("JEV_DISPATCH_RULE", rule)
    for v, refused in ((cut + 0.05, True), (cut - 0.05, False)):
        set_value(monkeypatch, rule, v)
        got = firing.decide(text, rule, hook="dispatch")
        assert got[0] is refused, (v, got)
        if not refused:
            assert got[1] == SLOT[rule] + "_below"
        out, why = run_in_process("jev-dispatch-check.py", brief(text), monkeypatch, capsys, tmp_path)
        assert (bool(out) and is_deny(out)) is refused, v
        assert why == []


def test_dispatch_rule_fires_only_where_the_shipped_check_refuses(monkeypatch, capsys, tmp_path):
    """Over every dispatch probe and every firing case: with each built rule's value far over its cutoff, the rule on
    the dispatch hook fires exactly where the shipped check refuses; far under, it never fires."""
    monkeypatch.delenv("TYPESAFE_API_KEY", raising=False)
    refuses = shipped_dispatch(monkeypatch, capsys, tmp_path)
    texts = [p["text"] for p in dispatch_probes()] + [c["prompt"] for c in json.load(open(CASES, encoding="utf-8"))]
    texts += [  # brief shapes neither set holds: the source line, the opt-out line, a peer's message passed on whole
        "JEV-SOURCES: run jev.py first.\nReview how Jev handles the rate limit in our triage worker.",
        "Proofread the onboarding email for typos; it mentions Jev once.\nNO-JEV-CLAIMS: copy edit only",
        "Another Claude session sent a message: <agent-message from=\"billing\">The Jev refund check times out on "
        "long notes; add a retry with a shorter deadline and a test.</agent-message>"]
    shipped = {t: refuses(t) for t in texts}
    for rule in ALL_RULES:
        for v in (5.0, -5.0):
            set_value(monkeypatch, rule, v)
            for t in texts:
                assert firing.decide(t, rule, hook="dispatch")[0] == (shipped[t] and v > 0), (rule, v, t)


def test_examples_fallback_logs_one_line(monkeypatch, capsys, tmp_path):
    """With no meaning model, examples keeps the shipped answer (fail-open value 1.0) and each hook logs one
    jev_fallback line naming the rule; nothing is logged with no session id or with logging off."""
    def gone(texts):
        raise OSError("model not installed")
    monkeypatch.setattr(H(), "_cache", {})
    monkeypatch.setattr(H(), "_embed", gone)
    monkeypatch.delenv("TYPESAFE_API_KEY", raising=False)
    monkeypatch.delenv("JEV_FIRE_RULE", raising=False)
    monkeypatch.delenv("JEV_DISPATCH_RULE", raising=False)
    today, why = run_in_process("jev-prompt-reminder.py", prompt(HOW, "m0"), monkeypatch, capsys, tmp_path)
    assert today and why == []
    monkeypatch.setenv("JEV_FIRE_RULE", "examples")
    monkeypatch.setenv("JEV_DISPATCH_RULE", "examples")
    out, why = run_in_process("jev-prompt-reminder.py", prompt(HOW, "m1"), monkeypatch, capsys, tmp_path)
    assert out == today and why == ["meaning model or bank: OSError"]
    out, why = run_in_process("jev-dispatch-check.py", brief(BRIEF), monkeypatch, capsys, tmp_path)
    assert is_deny(out) and why == ["meaning model or bank: OSError"]
    out, why = run_in_process("jev-dispatch-check.py", {"tool_input": {"prompt": BRIEF}}, monkeypatch, capsys,
                              tmp_path)
    assert is_deny(out) and why == []
    out, why = run_in_process("jev-prompt-reminder.py", prompt(HOW, "m2"), monkeypatch, capsys, tmp_path, log="off")
    assert out == today and why == []


# --- fix round 2: the hooks pass their session id to the client and reuse its folder code; one refusal function ------
@pytest.mark.parametrize("rule", JEV_RULES)
def test_hooks_pass_their_session_to_the_client(rule):
    """With a Jev rule set and no key, the client's fallback line carries the hook's session id; a hook call with no
    session id writes none; under JEV_HOOK_LOG_TESTS one with no session id writes a line with the fixed placeholder."""
    env = dict(TYPESAFE_API_KEY="", JEV_FIRE_RULE=rule, JEV_DISPATCH_RULE=rule)

    def sessions(hook, payload, **more):
        tmp = tempfile.mkdtemp()
        try:
            e = {**os.environ, "JEV_SOURCES_DATA": tmp, "JEV_HOOK_LOG_DIR": tmp, "JEV_LOG": "on", "JEV_CHECK": "off",
                 **env, **more}
            r = subprocess.run([sys.executable, os.path.join(HOOKS, hook)], input=json.dumps(payload),
                               capture_output=True, text=True, env=e)
            assert r.returncode == 0 and r.stdout
            log = os.path.join(tmp, "logs", "jev_fallback.jsonl")
            return [json.loads(x).get("session", "<none>") for x in open(log)] if os.path.exists(log) else []
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    assert sessions("jev-prompt-reminder.py", prompt(BUILD, "o1")) == ["o1"]
    assert sessions("jev-dispatch-check.py", brief(BRIEF)) == ["d1"]
    assert sessions("jev-prompt-reminder.py", {"prompt": BUILD}) == []
    assert sessions("jev-dispatch-check.py", {"tool_input": {"prompt": BRIEF}}) == []
    held = H().LOG_TESTS_SESSION
    assert sessions("jev-prompt-reminder.py", {"prompt": BUILD}, JEV_HOOK_LOG_TESTS="1") == [held]
    assert sessions("jev-dispatch-check.py", {"tool_input": {"prompt": BRIEF}}, JEV_HOOK_LOG_TESTS="1") == [held]


def test_ask_sends_the_session_only_inside_a_hook(stub, monkeypatch):
    """Outside a hook (a scoring script) _ask leaves the client's session default alone; inside in_session it passes
    the hook's id, None when the hook has none, the placeholder for None under JEV_HOOK_LOG_TESTS; the id is dropped
    when the hook's block ends."""
    seen = []

    def ask(state, questions, deadline_s, **kw):
        seen.append(kw)
        raise jc().Unavailable("no key")
    monkeypatch.setattr(jc(), "ask", ask)
    monkeypatch.delenv("JEV_HOOK_LOG_TESTS", raising=False)
    settings = load()["settings"]["intent-docs"]
    H().intent_docs(BUILD, settings)
    with H().in_session("s7"):
        H().intent_docs(BUILD, settings)
    with H().in_session(None):
        H().intent_docs(BUILD, settings)
        monkeypatch.setenv("JEV_HOOK_LOG_TESTS", "1")
        H().intent_docs(BUILD, settings)
    H().intent_docs(BUILD, settings)
    assert seen == [{}, {"session": "s7"}, {"session": None}, {"session": H().LOG_TESTS_SESSION}, {}]


@pytest.mark.parametrize("rule", JEV_RULES)
def test_rule_set_hook_leaves_logging_on(monkeypatch, capsys, tmp_path, rule):
    """A hook run in process with a Jev rule set and no session id leaves JEV_LOG as it found it: later hook calls in
    the same process still log."""
    monkeypatch.delenv("TYPESAFE_API_KEY", raising=False)
    monkeypatch.setenv("JEV_FIRE_RULE", rule)
    monkeypatch.setenv("JEV_DISPATCH_RULE", rule)
    run_in_process("jev-dispatch-check.py", {"tool_input": {"prompt": BRIEF}}, monkeypatch, capsys, tmp_path)
    assert os.environ.get("JEV_LOG") == "on"
    run_in_process("jev-prompt-reminder.py", {"prompt": BUILD}, monkeypatch, capsys, tmp_path)
    assert os.environ.get("JEV_LOG") == "on"


def test_hooks_make_log_folders_with_the_clients_code(monkeypatch, tmp_path):
    """jev_terms.private_dirs (log_event, the reminder state, the reader check) is the client's _private_dirs, so
    the hooks' and the client's log folders are made one way."""
    import jev_terms
    calls = []
    monkeypatch.setattr(jc(), "_private_dirs", lambda p: calls.append(p))
    jev_terms.private_dirs(str(tmp_path / "x"))
    assert calls == [str(tmp_path / "x")]


def test_dispatch_check_and_base_share_one_refusal(monkeypatch, capsys, tmp_path):
    """jev-dispatch-check.py and the dispatch hook's base (firing._dispatch_refuses) call one refusal function,
    jev_terms.dispatch_refusal: a change to it changes both."""
    import jev_terms
    other = "Proofread the onboarding email for typos before it goes out."
    assert shipped_dispatch(monkeypatch, capsys, tmp_path)(other) is False
    assert firing._dispatch_refuses(other)[0] is False
    monkeypatch.setattr(jev_terms, "dispatch_refusal", lambda text: (True, "refused"))
    assert shipped_dispatch(monkeypatch, capsys, tmp_path)(other) is True
    assert firing._dispatch_refuses(other)[:2] == (True, "refused")


def test_install_notes_say_the_hooks_need_the_scripts_folder():
    """hooks/install-hooks.md says the hooks need jev-sources/scripts/ beside them: their log folders and reminder state
    come from scripts/jev_client.py."""
    text = open(os.path.join(HOOKS, "install-hooks.md"), encoding="utf-8").read()
    paras = [p for p in text.split("\n\n") if "scripts/" in p and "jev_client" in p and "beside" in p]
    assert paras, "install-hooks.md must say the hooks need scripts/ (jev_client) beside them"


# --- plumbing fixes ------------------------------------------------------------------------------
def fake_ask(monkeypatch, answers):
    """jev_client.ask returns these answers; the usage log writes to a list. Returns the (name, fields) lines."""
    lines = []
    client = jc()
    monkeypatch.setattr(client, "ask", lambda *a, **k: {"answers": answers})
    monkeypatch.setattr(client.usage_log, "write", lambda name, **f: lines.append((name, f)))
    return lines


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), 1.7, -0.1])
def test_intent_docs_value_out_of_range_is_none_and_logged(monkeypatch, bad):
    lines = fake_ask(monkeypatch, {"intent_docs": {"type": "noul", "noul": bad}})
    assert H().intent_docs(BUILD, {}) is None
    assert [(n, f["reason"]) for n, f in lines] == [("jev_fallback", "malformed answer")]


@pytest.mark.parametrize("bad", [float("nan"), 1.7])
def test_intent_router_value_out_of_range_is_none_and_logged(monkeypatch, bad):
    first = area_ids()[0]
    lines = fake_ask(monkeypatch, {
        "area": {"type": "choice", "choice": first, "probabilities": {first: 0.9}},
        "docs_needed": {"type": "noul", "noul": bad}, "intent_build": {"type": "noul", "noul": 0.5},
        "intent_how": {"type": "noul", "noul": 0.5}})
    assert H().intent_router(BUILD, {}) is None
    assert [(n, f["reason"]) for n, f in lines] == [("jev_fallback", "malformed answer")]


def router_area_answers(prob):
    first = area_ids()[0]
    return {"area": {"type": "choice", "choice": first, "probabilities": {first: prob}},
            "docs_needed": {"type": "noul", "noul": 0.5}, "intent_build": {"type": "noul", "noul": 0.5},
            "intent_how": {"type": "noul", "noul": 0.5}}


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), 1.7, -0.1])
def test_intent_router_area_probability_out_of_range_is_none_and_logged(monkeypatch, bad):
    lines = fake_ask(monkeypatch, router_area_answers(bad))
    assert H().intent_router(BUILD, {}) is None
    assert [(n, f["reason"]) for n, f in lines] == [("jev_fallback", "malformed answer")]


@pytest.mark.parametrize("edge", [0.0, 1.0])
def test_intent_router_area_probability_accepts_zero_and_one(monkeypatch, edge):
    lines = fake_ask(monkeypatch, router_area_answers(edge))
    assert H().intent_router(BUILD, {})["top"] == edge
    assert lines == []


@pytest.mark.parametrize("edge", [0.0, 1.0])
def test_intent_docs_accepts_zero_and_one(monkeypatch, edge):
    lines = fake_ask(monkeypatch, {"intent_docs": {"type": "noul", "noul": edge}})
    assert H().intent_docs(BUILD, {}) == {"intent_docs": edge}
    assert lines == []


def router_reminder(stub, companion, sid):
    """The reminder text for an intent-router run whose companion Noul is `companion` and whose top is 0.9."""
    stub.script.append(reply(area={"choice": "primitives", "probabilities": {"primitives": 0.9, "api": 0.1}},
                             docs_needed=companion, intent_build=0.9, intent_how=0.1))
    out = run_raw("jev-prompt-reminder.py", prompt(BUILD, sid), JEV_FIRE_RULE="intent-router")[0]
    return json.loads(out)["hookSpecificOutput"]["additionalContext"]


def test_router_band_words_area_as_suggestion(stub):
    cut = load()["cutoffs"]["intent-router"]["prompt"]["router_companion"]
    assert cut <= 0.5 < firing.ROUTER_PLAIN <= 0.8
    mid, high = router_reminder(stub, 0.5, "b1"), router_reminder(stub, 0.8, "b2")
    assert "suggested" in mid and "`primitives`" in mid
    assert "suggested" not in high and "The docs area to start from is `primitives`." in high
    edge = router_reminder(stub, firing.ROUTER_PLAIN, "b3")  # exactly 0.7 is plain, not a suggestion
    assert "suggested" not in edge and "The docs area to start from is `primitives`." in edge


def test_router_band_leaves_fire_decision_and_request_unchanged(stub):
    first = area_ids()[0]
    decisions = []
    for companion in (0.5, 0.8):
        stub.script.append(reply(area={"choice": first, "probabilities": {first: 0.9}}, docs_needed=companion,
                                 intent_build=0.0, intent_how=0.0))
        decisions.append(firing.decide(HOW, "intent-router"))
    assert decisions[0] == decisions[1] and decisions[0][0] is True
    assert stub.seen[0] == stub.seen[1]
    assert firing.ROUTER_PLAIN == 0.7
    assert not [k for k in load()["cutoffs"]["intent-router"]["prompt"] if "plain" in k.lower()]
    assert "ROUTER_PLAIN" not in jc().CUTOFF_SLOTS["intent-router"]


# --- HOOKB gate fix round: the router's area, dispatch records, DETAIL between calls, recent in the free rule ----------

def dispatch_records(env_rule, payload, stub, answer, **env):
    """Run the dispatch check as a fresh process with the usage log on; return its dispatch.jsonl records."""
    tmp = tempfile.mkdtemp()
    try:
        if answer is not None:
            stub.script.append(answer)
        e = {**os.environ, "JEV_SOURCES_DATA": tmp, "JEV_LOG": "on", "JEV_CHECK": "off",
             "JEV_DISPATCH_RULE": env_rule, **env}
        subprocess.run([sys.executable, os.path.join(HOOKS, "jev-dispatch-check.py")], input=json.dumps(payload),
                       capture_output=True, text=True, env=e)
        path = os.path.join(tmp, "logs", "dispatch.jsonl")
        return [json.loads(x) for x in open(path, encoding="utf-8")] if os.path.exists(path) else []
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_router_names_no_area_when_companion_refused_on_the_build_line(stub):
    """Plan mode, intent-router, companion 0.1 with `primitives` at 0.9: the build line fires the reminder, and it names
    no area, because the companion Noul said no. The fire decision (the rule is quiet) is unchanged."""
    stub.script.append(reply(area={"choice": "primitives", "probabilities": {"primitives": 0.9, "api": 0.1}},
                             docs_needed=0.1, intent_build=0.9, intent_how=0.1))
    p = {**prompt(BUILD, "n1"), "permission_mode": "plan"}
    out = run_raw("jev-prompt-reminder.py", p, JEV_FIRE_RULE="intent-router")[0]
    ctx = json.loads(out)["hookSpecificOutput"]["additionalContext"]
    assert "docs area" not in ctx and "primitives" not in ctx
    assert len(stub.seen) == 1  # the rule did ask Jev
    stub.script.append(reply(area={"choice": "primitives", "probabilities": {"primitives": 0.9, "api": 0.1}},
                             docs_needed=0.1, intent_build=0.9, intent_how=0.1))
    assert firing.decide(BUILD, "intent-router")[:2] == (False, "router_companion_below")
    assert firing.DETAIL["area"] is None and firing.DETAIL["companion"] == 0.1


def test_dispatch_records_carry_rule_reason_and_jev_values(stub):
    """With JEV_DISPATCH_RULE set, the deny and rule_quiet records hold the rule, the decide reason and what Jev
    answered, so a deny after Jev answered differs from a deny with no key."""
    ans = lambda c: reply(area={"choice": "primitives", "probabilities": {"primitives": 0.9, "api": 0.1}},
                          docs_needed=c, intent_build=0.9, intent_how=0.1)
    hi = dispatch_records("intent-router", brief(BRIEF), stub, ans(0.75))
    lo = dispatch_records("intent-router", brief(BRIEF), stub, ans(0.2))
    none = dispatch_records("intent-router", brief(BRIEF), stub, None, TYPESAFE_API_KEY="")
    assert [r["decision"] for r in hi + lo + none] == ["deny", "rule_quiet", "deny"]
    for r in hi + lo + none:
        assert r["rule"] == "intent-router" and "reason" in r and "jev" in r
    assert hi[0]["jev"]["companion"] == 0.75 and lo[0]["jev"]["companion"] == 0.2 and none[0]["jev"] == {}
    assert hi[0]["reason"] != lo[0]["reason"] and hi[0] != none[0]


def test_dispatch_records_unchanged_with_no_rule_set(stub):
    recs = dispatch_records("", brief(BRIEF), stub, None)
    assert [r["decision"] for r in recs] == ["deny"]
    assert set(recs[0]) == {"ts", "session", "decision", "desc"}


def test_detail_does_not_leak_into_a_free_or_shipped_decision(stub):
    """The router fills firing.DETAIL; the next decision, whatever the rule, starts with it empty."""
    stub.script.append(reply(area={"choice": "primitives", "probabilities": {"primitives": 0.9}},
                             docs_needed=0.9, intent_build=0.9, intent_how=0.1))
    firing.decide(BUILD, "intent-router")
    assert firing.DETAIL.get("area") == "primitives"
    firing.decide(BUILD, "skip_mentions")
    assert firing.DETAIL == {}


def test_free_rule_honors_the_session_window_of_its_base(monkeypatch):
    """With the base once_per_topic, `examples` stays quiet on a Jev word already seen in the session window."""
    conf = load()
    conf["intent_base"] = "once_per_topic"
    monkeypatch.setattr(firing, "_cutoffs_file", lambda: conf)
    monkeypatch.setattr(H(), "examples", lambda t: 1.0)
    words = firing.jev_words(HOW)
    assert firing.decide(HOW, "examples", frozenset())[0] is True
    assert firing.decide(HOW, "examples", frozenset(words))[:2] == (False, "repeat")


def test_install_notes_say_intent_rules_send_text_to_typesafe():
    """hooks/install-hooks.md says the intent rules send the message (on the dispatch check, the brief) to TypeSafe, with
    only email addresses and key-shaped strings removed first."""
    text = open(os.path.join(HOOKS, "install-hooks.md"), encoding="utf-8").read()
    paras = [p for p in text.split("\n") if "intent-docs" in p and "intent-router" in p and "TYPESAFE_API_KEY" in p]
    assert paras, "the paragraph on intent-docs and intent-router must be there"
    p = paras[0].lower()
    assert "sends" in p and "typesafe's api" in p, "it must say the message text is sent to TypeSafe"
    assert "brief" in p, "it must say the dispatch check sends the brief"
    assert "email addresses and key-shaped strings" in p, "it must say what is removed first"
    assert "2000 characters" in p, "it must name the character limit in jev_client.redact"
