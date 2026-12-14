"""The setup switch: JEV_SOURCES_SETUP names the switches a run turns on, joined by +. Read in setups.py only."""
import json, os, subprocess, sys
import pytest

CODE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(CODE, "scripts")
from dated_library import TRIAL, needs_trial  # the dated library copy: JEV_SOURCES_TEST_LIBRARY
# 100 questions written for this test (never study or held-out rows) and what today's routing gave for each, recorded
# on the dated library at the commit that rebuilt the topic map, before any switch did anything.
NO_SWITCH_QUESTIONS = os.path.join(CODE, "tests", "no_switch_questions.json")
NO_SWITCH_ROUTES = os.path.join(CODE, "tests", "no_switch_routes.json")


@pytest.fixture
def setups(monkeypatch):
    monkeypatch.delenv("JEV_SOURCES_SETUP", raising=False)
    sys.path.insert(0, SCRIPTS)
    sys.modules.pop("setups", None)
    import setups as S
    yield S
    sys.modules.pop("setups", None)


def test_known_names_are_the_built_parts(setups):
    """Only switches this branch builds are known, so a part that was never built cannot run today's routing under
    its name; no name starts with "jev" (December's runner treats setups named jev* apart)."""
    assert setups.KNOWN == ("wide", "rerank", "rerank-narrow", "free-trim")
    assert setups.JEV == ("rerank", "rerank-narrow")
    assert not any(n.startswith("jev") for n in setups.KNOWN)


def test_unset_turns_nothing_on(setups, monkeypatch):
    assert setups.active() == frozenset() and not setups.on("rerank") and not setups.jev_on()
    monkeypatch.setenv("JEV_SOURCES_SETUP", " + ")
    assert setups.active() == frozenset()


def test_pair_turns_both_on(setups, monkeypatch):
    monkeypatch.setenv("JEV_SOURCES_SETUP", "rerank+free-trim")
    assert setups.active() == frozenset({"rerank", "free-trim"})
    assert setups.on("rerank") and setups.on("free-trim") and setups.jev_on()
    monkeypatch.setenv("JEV_SOURCES_SETUP", "free-trim")
    assert not setups.jev_on()  # the free trim asks Jev nothing


def test_unknown_switch_exits_with_its_name(setups, monkeypatch, tmp_path):
    """A typo, a retired trial name or a part this branch did not build stops the run and names itself, in the module
    and through route.py, which prints nothing on stdout."""
    for name in ("rernak", "front", "rerank+tag-map"):
        monkeypatch.setenv("JEV_SOURCES_SETUP", name)
        with pytest.raises(SystemExit) as e:
            setups.active()
        unknown = str(e.value.code).split("(known:")[0]
        assert unknown.endswith(name.split("+")[-1] + " "), unknown
    env = {k: v for k, v in os.environ.items() if k not in ("JEV_SOURCES_SETUP", "JEV_SEMANTIC")}
    env.update(JEV_SOURCES_SETUP="rernak", JEV_LOG="off", JEV_CHECK="off", JEV_SEMANTIC="off",
               JEV_SOURCES_DATA=str(tmp_path))
    r = subprocess.run([sys.executable, os.path.join(SCRIPTS, "route.py"), "How do I pin a model?"],
                       capture_output=True, text=True, env=env)
    assert r.returncode != 0 and "rernak" in r.stderr and r.stdout == ""


def test_switch_read_in_one_place():
    """No file in the skill but setups.py names the variable: scripts, hooks, refresh.sh and the rest; tests aside."""
    readers = []
    for dirpath, dirnames, filenames in os.walk(CODE):
        dirnames[:] = [d for d in dirnames if d not in ("tests", "__pycache__")]
        for name in filenames:
            p = os.path.join(dirpath, name)
            if p != os.path.join(SCRIPTS, "setups.py") and b"JEV_SOURCES_SETUP" in open(p, "rb").read():
                readers.append(os.path.relpath(p, CODE))
    assert readers == []
    assert "JEV_SOURCES_SETUP" in open(os.path.join(SCRIPTS, "setups.py"), encoding="utf-8").read()


def routed(route, q):
    """What one route call picked, in order: the parts of its result a switch could move."""
    r = route.route(q)
    return {"q": q, "sections": [s["id"] for s in r["sections"]], "definitions": [s["id"] for s in r["definitions"]],
            "topics": r["topics"], "semantic": r["semantic"]}


@needs_trial
def test_no_switch_routes_as_main(monkeypatch):
    """With no switch on, every one of the 100 questions routes exactly as the recorded file says."""
    import numpy, model2vec  # noqa: F401  a missing one would turn meaning matching off: fail, never skip
    questions = json.load(open(NO_SWITCH_QUESTIONS, encoding="utf-8"))
    assert len(questions) == 100 and len(set(questions)) == 100
    want = json.load(open(NO_SWITCH_ROUTES, encoding="utf-8"))
    monkeypatch.delenv("JEV_SOURCES_SETUP", raising=False)
    monkeypatch.delenv("JEV_SEMANTIC", raising=False)
    monkeypatch.setenv("JEV_SOURCES_DATA", TRIAL)
    sys.path.insert(0, SCRIPTS)
    # paths reads JEV_SOURCES_DATA at import: an earlier test file may have left route loaded on another library
    held = ("route", "jev", "read", "paths", "semantic", "applicability", "usage_log", "setups")
    for m in held:
        sys.modules.pop(m, None)
    import route
    try:
        got = [routed(route, q) for q in questions]
    finally:
        for m in held:
            sys.modules.pop(m, None)
    assert [g["q"] for g in want] == questions
    diff = [g["q"] for g, w in zip(got, want) if g != w]
    assert not diff, f"{len(diff)} of 100 route differently, first: {diff[:3]}"


@pytest.fixture
def route(setups, monkeypatch):
    monkeypatch.delenv("JEV_SEMANTIC", raising=False)
    sys.modules.pop("route", None)
    import route as R
    yield R
    sys.modules.pop("route", None)


def test_wide_limits(route, monkeypatch):
    """Task 2 Step 2: the `wide` switch, or wide=True, sets the keyword-and-topic limit to 16, per_page to 99 and the
    sections added by meaning to 6; it moves the defaults only, never a value the caller passes, and wide=False wins
    over the switch."""
    assert route.limits() == (10, 2, route.SEM_ADD) == (10, 2, 2)
    assert route.limits(wide=True) == (16, 99, 6)
    assert route.limits(limit=30, per_page=3, wide=True) == (30, 3, 6)
    monkeypatch.setenv("JEV_SOURCES_SETUP", "wide")
    assert route.limits() == (16, 99, 6)
    assert route.limits(wide=False) == (10, 2, 2)


@needs_trial
def test_route_wide_returns_the_limit_16_list(route, monkeypatch):
    """route(q, wide=True) is the limit-16 list rerank's candidates come from: the same sections as limit 16,
    per_page 99 and 6 added by meaning passed by hand, the same as the `wide` switch, and longer than today's list."""
    import numpy, model2vec  # noqa: F401  a missing one would turn meaning matching off: fail, never skip
    monkeypatch.setenv("JEV_SOURCES_DATA", TRIAL)
    questions = json.load(open(NO_SWITCH_QUESTIONS, encoding="utf-8"))[:20]
    ids = lambda r: [s["id"] for s in r["sections"]]
    wide = [ids(route.route(q, wide=True)) for q in questions]
    today = [ids(route.route(q)) for q in questions]
    monkeypatch.setenv("JEV_SOURCES_SETUP", "wide")
    assert [ids(route.route(q)) for q in questions] == wide
    monkeypatch.delenv("JEV_SOURCES_SETUP")
    monkeypatch.setattr(route, "SEM_ADD", 6)
    assert [ids(route.route(q, limit=16, per_page=99)) for q in questions] == wide
    assert sum(len(w) > len(t) for w, t in zip(wide, today)) >= len(questions) // 2
    assert max(len(w) for w in wide) > 10
