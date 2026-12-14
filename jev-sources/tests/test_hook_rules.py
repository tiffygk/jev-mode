"""Task 11: the built hook rules (prototype 7's intent-docs and intent-router; builder H2 adds examples). Each rule
runs only where the base rule fires, reads its cutoffs, settings and base rule from hooks/hook_cutoffs.json, and on
any Jev failure gives the shipped rule's answer. Every test talks to a local stub through TYPESAFE_API_BASE or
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

BUILD = "Wire Jev into the comment moderation queue so rude comments get held."
HOW = "How does Jev count input tokens when several questions share one state?"
CHORE = "Rename jev_scratch.py to scratch_jev.py and commit it."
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
    if rule == "intent-docs":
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
        pytest.skip("hook_cutoffs.json has no freeze_hash map yet (Task 11 Step 4 writes it)")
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


def test_rule_fires_only_where_skip_mentions_fires(stub):
    """Over every firing case: a rule never fires where skip_mentions is quiet (and asks Jev nothing there), and with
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
    """The base rule a Jev rule runs behind is hook_cutoffs.json's intent_base; it must name a rule that asks Jev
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


@pytest.mark.parametrize("rule", JEV_RULES)
def test_dispatch_rule_filters_only_refusals(stub, rule):
    """The dispatch rule only ever turns a refusal into an allow: a brief today's check allows stays allowed with no
    Jev call; a refused brief is allowed when the rule is quiet and still refused when it fires."""
    allowed = ["Proofread the onboarding email for typos; it mentions Jev once.\nNO-JEV-CLAIMS: copy edit only",
               "Fix the flaky date parser test in utils/dates.py.",
               "Move the Jev retry helpers into lib/ and commit the change.",
               "JEV-SOURCES: run jev.py first.\nReview how Jev handles the rate limit in our triage worker."]
    stub.always = answers_for(rule, True)
    for text in allowed:
        assert run_raw("jev-dispatch-check.py", brief(text), JEV_DISPATCH_RULE=rule)[0] == ""
    assert stub.seen == []
    stub.always = answers_for(rule, False)
    assert run_raw("jev-dispatch-check.py", brief(BRIEF), JEV_DISPATCH_RULE=rule)[0] == ""
    assert len(stub.seen) == 1
    stub.always = answers_for(rule, True)
    out = json.loads(run_raw("jev-dispatch-check.py", brief(BRIEF), JEV_DISPATCH_RULE=rule)[0])
    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"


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


def run_in_process(hook, payload, monkeypatch, capsys, tmp_path):
    """The hook's main() in this process, so firing.CUTOFFS_PATH can point at a damaged copy: (stdout, the reasons of
    the jev_fallback lines logged)."""
    import importlib.util, io
    data = tmp_path / "data"
    monkeypatch.setenv("JEV_SOURCES_DATA", str(data))
    monkeypatch.setenv("JEV_HOOK_LOG_DIR", str(tmp_path))
    monkeypatch.setenv("JEV_LOG", "on")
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


@pytest.mark.parametrize("rule", JEV_RULES)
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
    """Every built rule's fit_on entry names, for each hook and each slot CUTOFF_SLOTS lists, the Task 8 step and
    results file its cutoff came from, and says whether the slot was swept or set (fixed); a fixed slot names no rows."""
    d = load()
    for rule in d["cutoffs"]:
        for hook in ("prompt", "dispatch"):
            fit = d["fit_on"][rule][hook]
            assert set(fit) == set(jc().CUTOFF_SLOTS[rule]), (rule, hook)
            for slot, e in fit.items():
                assert "Task 8 Step 4 (smoke/results/hooks.json" in e["from"], (rule, hook, slot)
                assert isinstance(e["fixed"], bool), (rule, hook, slot)
                assert ("n" in e) != e["fixed"], (rule, hook, slot)
    for hook in ("prompt", "dispatch"):  # router_top was set to 0.5 in Task 8, never swept
        assert d["fit_on"]["intent-router"][hook]["router_top"]["fixed"] is True


# --- prototype 7 ------------------------------------------------------------------------------------------------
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
