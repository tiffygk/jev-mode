import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "hooks"))
import pytest
from firing import decide, RULES, step, WINDOW

CONT = "This session is being continued from a previous conversation that ran out of context. Jev plans ..."


def test_current_matches_todays_hook():
    assert decide("is a Noul right here?", "current")[0]
    assert not decide("make a choice of font", "current")[0]


def test_continuation_skipped_except_current():
    assert decide(CONT, "current")[0]
    for r in ("skip_continuations", "needs_design_word", "once_per_topic", "combined"):
        assert decide(CONT, r) == (False, "continuation", ["jev"])


def test_design_word_needed():
    assert decide("fix the table in the jevaluate README", "needs_design_word")[:2] == (False, "no_design_word")
    assert decide("should Jev get one request with all the questions?", "needs_design_word")[0]


def test_repeat_only_suppresses_same_words():
    assert decide("does Jev batch questions?", "once_per_topic", frozenset({"jev"}))[1] == "repeat"
    assert decide("is a Noul right for this?", "once_per_topic", frozenset({"jev"}))[0]


def test_handback_and_non_text():
    assert decide("<task-notification> Jev done", "combined")[1] == "handback"
    assert decide(None, "combined") == (False, "handback", [])


def test_unknown_rule():
    with pytest.raises(ValueError):
        decide("Jev", "nope")


def test_1_14_terms_count_except_in_current():
    q = "should I use a Box question to find the mug in this photo?"
    assert not decide(q, "current")[0]
    assert decide(q, "skip_continuations")[0]
    assert not decide("put the logo in a box on the slide", "skip_continuations")[0]


def test_danger_zone_header_in_backticks():
    q = "does `TypeSafe-Danger-Zone-Images` change the limits?"
    assert decide(q, "skip_continuations")[0]
    assert not decide(q, "current")[0]


def test_step_walks_a_session():
    state = {}
    fire, reason, words, state = step(state, "does Jev batch questions?", "once_per_topic")
    assert (fire, reason, words) == (True, "jev_design", ["jev"])
    fire, reason, words, state = step(state, "<task-notification> done", "once_per_topic")
    assert (fire, reason) == (False, "handback")
    fire, reason, words, state = step(state, "fix the README table", "once_per_topic")
    assert (fire, reason) == (False, "no_jev_word")
    fire, reason, words, state = step(state, "and does Jev cap tokens?", "once_per_topic")
    assert (fire, reason) == (False, "repeat")
    fire, reason, words, state = step(state, "is a Noul right here?", "once_per_topic")
    assert fire and words == ["noul"]
    fire, reason, words, state = step(state, "is a Noul still right?", "once_per_topic")
    assert (fire, reason) == (False, "repeat")
    assert state["n"] == 6
    for _ in range(10):
        fire, reason, words, state = step(state, "fix the README table", "once_per_topic")
    fire, reason, words, state = step(state, "does Jev batch questions?", "once_per_topic")
    assert fire and words == ["jev"]



# Step 4.8 (2026-11-30): skip_mentions reads one message and stays quiet on kinds of message that only mention Jev.
# One test per kind of development row it decides differently from skip_continuations; messages are invented.
NEW = "skip_mentions"


def test_skip_mentions_is_a_rule():
    assert NEW in RULES


def test_relayed_status_note_quiet():
    for p in ["message from the billing session: the Jev retry fix is merged, moving on to the export task",
              "Status update from another session: Jev keys rotated, nothing else changed.",
              "relayed from the docs session: the Jev pricing page is fixed"]:
        assert decide(p, NEW)[:2] == (False, "relayed_note"), p
        assert decide(p, "skip_continuations")[0], p
    # a note only counts when the message opens with it
    assert decide("does Jev cap tokens per request? the other session's note is below", NEW)[0]


def test_hook_talk_quiet():
    for p in ["why did the reminder hook fire on my jev message just now?", "turn off the jev dispatch hook for this run"]:
        assert decide(p, NEW)[:2] == (False, "hook_talk"), p
        assert decide(p, "skip_continuations")[0], p


def test_jev_sources_named_as_the_tool_fires_as_today():
    # fix round 3: quieting the skill's own name added nothing on the development half, so that family is dropped and the
    # name counts as a Jev word, as under skip_continuations
    for p in ["Jev Sources should index the cookbooks after each refresh", "make the jev-sources README shorter",
              "use Jev Sources to check whether Jev caps tokens per call", "what do the Jev sources say about batching questions?"]:
        assert decide(p, NEW)[0] and decide(p, "skip_continuations")[0], p


def test_repo_chore_quiet():
    for p in ["rebase the jev branch onto main and push", "did CI pass on the jev PR?",
              "squash-merge the jev fixes once the checks are green", "write release notes for the jev commits since v2"]:
        assert decide(p, NEW)[:2] == (False, "repo_chore"), p
        assert decide(p, "skip_continuations")[0], p
    # a chore beside a question about how Jev works still fires
    assert decide("CI fails because each Jev call sends one Noul per request; should we batch the questions?", NEW)[0]


def test_move_or_rename_quiet():
    for p in ["move the jev fixtures into tests/data/", "rename the jev worker to tagger in the compose file"]:
        assert decide(p, NEW)[:2] == (False, "repo_chore"), p
        assert decide(p, "skip_continuations")[0], p
    assert decide("move the Jev check to after the draft and ask a Noul question there", NEW)[0]
    assert decide("rename the jev step and then implement retries for it", NEW)[0]


def test_snake_case_jev_identifier_fires():
    for p in ["add retries to jev_router when the call times out", "why does jev_triage return the wrong team?"]:
        assert decide(p, NEW)[0], p
        assert not decide(p, "skip_continuations")[0], p
    assert not decide("set JEV_LOG=off for this test run", NEW)[0]  # an all-caps setting names the tooling
    assert not decide("open `jev_router.py` and count the lines", NEW)[0]  # a file name, as today


def test_skip_mentions_keeps_continuations_and_handbacks_quiet():
    assert decide(CONT, NEW) == (False, "continuation", ["jev"])
    assert decide("<task-notification> Jev done", NEW)[1] == "handback"
    assert decide("is a Noul right here?", NEW)[0]


# Fix round 1 (review of 7262cd1). C1/I1: a chore is let through only when the message asks for nothing but the chore;
# each request below asks for Jev work beside a chore and must fire (the review's probes).
def test_chore_beside_jev_work_fires():
    for p in ["fix the timeout bug in the jev client, then cherry-pick it onto release",
              "CI is red because the jev classifier returns the wrong label for refunds, can you debug it?",
              "add retries to the jev tagger and move the timeout to config",
              "why does the jev router send everything to billing? the CI run shows it",
              "review the jev integration PR and rebase it if it conflicts"]:
        assert decide(p, NEW)[0], p


# I2: the skill's name still counts as Jev when the message asks a question.
def test_question_beside_the_tools_name_fires():
    for p in ["what do the jev sources say about rate limits?", "how does Jev Sources pick the model version"]:
        assert decide(p, NEW)[0], p


# I3: each kind in a general form, not one development row's wording.
def test_general_forms_of_each_kind_quiet():
    for p in ["push the jev branch and open a PR", "tag the jev release v1.3 and push the tag",
              "is the jev deployment done?", "merge main into the jev branch"]:
        assert decide(p, NEW)[:2] == (False, "repo_chore"), p
    # fix round 2: "put" and "shove" are gone ("put the jev classifier in the triage folder so the router can call it")
    for p in ["move the jev csv exports to the archive folder", "mv the jev notebooks into old/"]:
        assert decide(p, NEW)[:2] == (False, "repo_chore"), p
    assert decide("move the Jev retry logic into a shared helper", NEW)[0]  # moving code, not files
    for p in ["Billing session update: the Jev cost report went out", "From the docs session, a note: Jev pricing page fixed."]:
        assert decide(p, NEW)[:2] == (False, "relayed_note"), p
    # fix round 2: only this skill's own hooks ("my prompt hook sends each message to jev" is the user's own hook)
    assert decide("is the reminder hook why my jev message got a note?", NEW)[:2] == (False, "hook_talk")


# M1: a request inside a relayed note still fires.
def test_request_inside_a_note_fires():
    assert decide("Note from the other session: please implement the Jev retry wrapper next", NEW)[0]

# Fix round 2 (re-review of fc4e0c3, N1 to N3): the probe set. Must-act requests that each hold a word the rule reads as
# a quiet signal (version control, CI and deploy; named hooks; session and note words), the re-review's probes, and
# must-quiet requests of the kinds the rule exists for. The prompt hook acts when it fires or adds the build line.
import json as _json
from firing import DEFAULT_RULE as _DEFAULT, build_line as _build_line
with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "firing_probes_4_8.json"), encoding="utf-8") as _f:
    PROBES = [p for p in _json.load(_f)["probes"] if p["hook"] == "prompt"]


# A must-act probe the rule leaves quiet is kept, tested as an expected failure (strict): "known_limit" gives the reason.
@pytest.mark.parametrize("probe", [pytest.param(p, marks=pytest.mark.xfail(strict=True, reason=p["known_limit"]))
                                   if p.get("known_limit") else p for p in PROBES],
                         ids=[f"{p['expect']}-{p['kind']}-{i}" for i, p in enumerate(PROBES)])
def test_prompt_probe(probe):
    t = probe["text"]
    acts = decide(t, _DEFAULT)[0] or _build_line(t, None, frozenset())
    assert acts == (probe["expect"] == "act"), (t, decide(t, _DEFAULT)[:2])


# firing_report.py, on small invented logs in the shapes route.py, read.py, jev.py and the jev-ledger hook write.
import hashlib, json
SCRIPTS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts")


def _report(data, since=None):
    sys.path.insert(0, SCRIPTS)
    import firing_report
    return firing_report.report(str(data), since)


def _write(data, name, rows):
    d = data / "logs"; d.mkdir(parents=True, exist_ok=True)
    (d / name).write_text("".join(json.dumps(r) + "\n" for r in rows))


def _rem(ts, session, fire, reason, words, cwd="/w"):
    return {"ts": ts, "session": session, "cwd": cwd, "fire": fire, "reason": reason, "rule": "skip_continuations",
            "words": words, "chars": 10, "prompt": "p"}


REMINDERS = [
    _rem("2026-10-14T10:00:00Z", "s1", True, "jev_design", ["jev"]),
    _rem("2026-10-14T10:05:00Z", "s1", False, "no_jev_word", []),
    _rem("2026-10-14T11:00:00Z", "s2", True, "jev_word", ["noul", "jev"]),
    _rem("2026-10-15T09:00:00Z", "s3", False, "continuation", ["jev"]),
]


def test_report_counts_per_day_and_since(tmp_path):
    _write(tmp_path, "reminder.jsonl", REMINDERS)
    out = _report(tmp_path)
    assert "2026-10-14  prompts=3  fires=2  rate=67%" in out
    assert "2026-10-15  prompts=1  fires=0  rate=0%" in out
    assert "jev_design=1" in out and "no_jev_word=1" in out and "continuation=1" in out
    assert "jev=2" in out and "noul=1" in out
    assert "2026-10-14  prompts" not in _report(tmp_path, "2026-10-15")


def test_report_without_plan_b_logs_has_no_join_section(tmp_path):
    _write(tmp_path, "reminder.jsonl", REMINDERS)
    assert "Join:" not in _report(tmp_path)


def _route(ts, question, sections, cwd="/w"):
    return {"ts": ts, "question": question, "constraint": None, "topics": [], "semantic": False, "cwd": cwd,
            "sections": [{"id": i, "depth": d, "kind": "reference", "by": "topic"} for i, d in sections]}


def _jev_route(ts, question, sections):  # jev.py: one line per phrasing, no cwd
    return {"ts": ts, "question": question, "model": None, "via": "jev.py", "semantic": "off",
            "sections": [{"id": i, "depth": d, "kind": "reference", "by": "topic"} for i, d in sections]}


def _led(tmp_path, session, rows):
    d = tmp_path / "logs" / "ledger"; d.mkdir(parents=True, exist_ok=True)
    name = hashlib.sha1(session.encode()).hexdigest()[:16] + ".jsonl"
    (d / name).write_text("".join(json.dumps(dict(r, session=session, cwd="/w")) + "\n" for r in rows))


def test_report_joins_by_session_ledger(tmp_path):
    h = lambda s: hashlib.sha1(s.encode()).hexdigest()[:16]
    _write(tmp_path, "reminder.jsonl", REMINDERS)
    _write(tmp_path, "route.jsonl", [_route("2026-10-14T10:02:00Z", "q1", [("docs/a#1", "READ FULL")]),
                                     _route("2026-10-15T09:30:00Z", "q-missed", [("docs/c#3", "READ FULL")])])
    _write(tmp_path, "read.jsonl", [{"ts": "2026-10-14T10:03:00Z", "id": "docs/a#1", "extract": False, "tokens": 10}])
    # The hook marks each routed ref with its depth; read refs carry none.
    _led(tmp_path, "s1", [
        {"ts": "2026-10-14T10:02:00Z", "event": "routed", "refs": ["a.md#One (READ FULL)", "b.md#Two (READ FULL)", "x.md#Ex (EXTRACT)"]},
        {"ts": "2026-10-14T10:03:00Z", "event": "read", "refs": ["a.md#One"]}])
    _led(tmp_path, "s3", [{"ts": "2026-10-15T09:30:00Z", "event": "routed", "refs": ["c.md#Three (READ FULL)"]}])
    out = _report(tmp_path)
    assert "Join: by session (ledger)" in out
    assert "Fires with no source call afterwards: 1" in out   # s2 fired at 11:00, never routed
    assert "2026-10-14T11:00:00Z" in out
    assert "Source calls with no fire before them: 1" in out  # s3 routed with no fire
    assert "2026-10-15T09:30:00Z" in out
    unread = out.split("READ FULL sections routed but never read: ")[1]
    assert unread.startswith("2\n") and "    b.md#Two\n" in unread and "    c.md#Three\n" in unread
    assert "a.md#One" not in unread and "x.md#Ex" not in unread and "(READ FULL)" not in unread


def test_report_session_that_used_only_jev_py(tmp_path):
    # jev.py routes and reads in one call; the hook logs only a "read" event for it.
    _write(tmp_path, "reminder.jsonl", [_rem("2026-10-14T10:00:00Z", "s1", True, "jev_word", ["jev"])])
    _write(tmp_path, "route.jsonl", [_jev_route("2026-10-14T10:01:00Z", "q", [("docs/a#1", "READ FULL")])])
    _led(tmp_path, "s1", [{"ts": "2026-10-14T10:01:00Z", "event": "read", "refs": ["a.md#One"]}])
    out = _report(tmp_path)
    assert "Fires with no source call afterwards: 0" in out
    assert "Source calls with no fire before them: 0" in out
    assert "READ FULL sections routed but never read: 0" in out


def test_report_falls_back_to_cwd_and_window(tmp_path):
    _write(tmp_path, "reminder.jsonl", [
        _rem("2026-10-14T10:00:00Z", "s1", True, "jev_word", ["jev"], cwd="/a"),
        _rem("2026-10-14T12:00:00Z", "s2", True, "jev_word", ["jev"], cwd="/b")])
    _write(tmp_path, "route.jsonl", [
        _route("2026-10-14T10:10:00Z", "in window", [("docs/a#1", "READ FULL"), ("docs/b#2", "EXTRACT")], cwd="/a"),  # 10 min after the /a fire: matched
        _route("2026-10-14T12:20:00Z", "too late", [("docs/c#3", "READ FULL")], cwd="/b")])                          # 20 min after: not matched
    _write(tmp_path, "read.jsonl", [
        {"ts": "2026-10-14T10:11:00Z", "id": "docs/a#1", "extract": True, "tokens": 5},    # an extract is not a full read
        {"ts": "2026-10-14T10:12:00Z", "id": "docs/b#2", "extract": False, "tokens": 50}])  # read in full, but never READ FULL
    out = _report(tmp_path)
    assert "Join: by cwd + 15-minute window (no session ledger)" in out
    assert "Fires with no source call afterwards: 1" in out
    assert "2026-10-14T12:00:00Z" in out
    assert "Source calls with no fire before them: 1" in out
    assert "too late" in out and "in window" not in out.split("Source calls with no fire")[1]
    assert "READ FULL sections routed but never read: 2" in out
    assert "    docs/a#1" in out and "    docs/c#3" in out and "    docs/b#2" not in out


def test_report_with_routes_and_no_read_log(tmp_path):
    _write(tmp_path, "reminder.jsonl", [_rem("2026-10-14T10:00:00Z", "s1", True, "jev_word", ["jev"], cwd="/a"),
                                        _rem("2026-10-14T12:00:00Z", "s2", True, "jev_word", ["jev"], cwd="/b")])
    _write(tmp_path, "route.jsonl", [_route("2026-10-14T10:10:00Z", "q", [("docs/a#1", "READ FULL"), ("docs/b#2", "EXTRACT")], cwd="/a")])
    out = _report(tmp_path)
    assert "Join: by cwd + 15-minute window" in out
    assert "Fires with no source call afterwards: 1" in out
    assert "READ FULL sections routed but never read: 1" in out and "    docs/a#1" in out


def test_report_counts_read_full_definitions(tmp_path):
    route = dict(_route("2026-10-14T10:10:00Z", "q", [("docs/a#1", "READ FULL")]),
                 definitions=[{"id": "docs/d#1", "depth": "READ FULL", "kind": "reference"},
                              {"id": "docs/d#2", "depth": "EXTRACT", "kind": "reference"}])
    _write(tmp_path, "reminder.jsonl", [_rem("2026-10-14T10:00:00Z", "s1", True, "jev_word", ["jev"])])
    _write(tmp_path, "route.jsonl", [route])
    _write(tmp_path, "read.jsonl", [{"ts": "2026-10-14T10:11:00Z", "id": "docs/a#1", "extract": False, "tokens": 9}])
    out = _report(tmp_path)
    assert "READ FULL sections routed but never read: 1" in out and "    docs/d#1" in out and "docs/d#2" not in out


def test_report_prints_log_text_without_control_characters(tmp_path):
    _write(tmp_path, "reminder.jsonl", [_rem("2026-10-14T10:00:00Z", "s1", False, "no_jev_word", ["a\x1b[2Jb"])])
    _write(tmp_path, "route.jsonl", [_route("2026-10-14T10:10:00Z", "q\x1b]0;x\x07", [("docs/\x1b[31ma#1", "READ FULL")])])
    out = _report(tmp_path)
    assert "\x1b" not in out and "\x07" not in out
    assert "a?[2Jb=1" in out and "    docs/?[31ma#1" in out
    _write(tmp_path, "reminder.jsonl", [_rem("\x1b[2J2026-10-14", "s1", False, "no_jev_word", ["a"])])  # the date column
    out = _report(tmp_path)
    assert "\x1b" not in out and "?[2J2026-1  prompts=1" in out


def test_report_cwd_join_with_jev_py_lines(tmp_path):
    # jev.py's route lines have no cwd and come one per phrasing with the same ts.
    _write(tmp_path, "reminder.jsonl", [_rem("2026-10-14T10:00:00Z", "s1", True, "jev_word", ["jev"], cwd="/a")])
    _write(tmp_path, "route.jsonl", [
        _jev_route("2026-10-14T10:05:00Z", "q one way", [("docs/a#1", "READ FULL")]),   # after the fire: matched
        _jev_route("2026-10-14T10:05:00Z", "q another way", [("docs/a#1", "READ FULL")]),
        _jev_route("2026-10-14T13:00:00Z", "later, no fire", [("docs/b#2", "READ FULL")]),
        _jev_route("2026-10-14T13:00:00Z", "later, rephrased", [("docs/b#2", "READ FULL")])])
    _write(tmp_path, "read.jsonl", [{"ts": "2026-10-14T10:05:00Z", "id": "docs/a#1", "extract": False, "tokens": 9, "via": "jev.py"}])
    out = _report(tmp_path)
    assert "Fires with no source call afterwards: 0" in out
    assert "Source calls with no fire before them: 1" in out and "later, no fire" in out
    assert "READ FULL sections routed but never read: 1" in out and "    docs/b#2" in out


# Bars: each data set gets its own, measured with the kept rule (skip_mentions, step 4.8 fix round 3) on the data the
# test reads, per message with no session state, each minus 0.05 and rounded down to 3 decimals.
CASES_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "firing_cases.json")
with open(CASES_PATH, encoding="utf-8") as _f:
    CASES = json.load(_f)
# firing_cases.json (60 invented cases), fix round 3: recall 24/24 = 1.0, specificity 19/36 = 0.5278 ("current" scores
# 18/36). The invented set weighs messages that only name Jev tools or TypeSafe far more than real prompts do. Widening
# the matcher lowers specificity.
PUBLIC_RECALL_BAR, PUBLIC_SPECIFICITY_BAR = 0.95, 0.477
# The owner's blind-labeled real prompts of 2026-10-14 (JEV_FIRING_PRIVATE_CASES, unsure rows dropped), fix round 3:
# recall 69/77 = 0.8961, specificity 198/321 = 0.6168 (skip_continuations: 69/77 and 197/321).
RECALL_BAR, SPECIFICITY_BAR = 0.846, 0.566

def rates(rows, rule):
    pos = [r for r in rows if r[1]]
    neg = [r for r in rows if not r[1]]
    fired = lambda p: decide(p, rule)[0]
    return sum(fired(p) for p, _ in pos) / max(len(pos), 1), sum(not fired(p) for p, _ in neg) / max(len(neg), 1)


def test_public_cases():
    from firing import DEFAULT_RULE
    rows = [(c["prompt"], c["should_fire"]) for c in CASES]
    recall, spec = rates(rows, DEFAULT_RULE)
    print(f"public recall={recall} specificity={spec}")
    assert recall >= PUBLIC_RECALL_BAR, f"recall {recall:.2f}"
    assert spec >= PUBLIC_SPECIFICITY_BAR, f"specificity {spec:.2f}"


@pytest.mark.skipif(not os.environ.get("JEV_FIRING_PRIVATE_CASES"), reason="real labeled prompts live only on the owner's machine")
def test_private_cases():
    from firing import DEFAULT_RULE
    with open(os.environ["JEV_FIRING_PRIVATE_CASES"], encoding="utf-8") as f:
        rows = [json.loads(l) for l in f if l.strip()]
    recall, spec = rates([(r["prompt"], r["label"] == "yes") for r in rows if r["label"] != "unsure"], DEFAULT_RULE)
    assert recall >= RECALL_BAR and spec >= SPECIFICITY_BAR, f"recall {recall:.2f}, specificity {spec:.2f}"
