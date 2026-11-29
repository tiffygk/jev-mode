"""The setup switch: JEV_SOURCES_SETUP names the trial setups a run turns on, joined by +. Read in setups.py only."""
import os, re, subprocess, sys
import pytest

CODE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(CODE, "scripts")
# the dated library copy the eval runs on, used read only; the tests that route skip without it
TRIAL = os.path.expanduser("~/.claude/jev-sources-trials/library-2026-11-29")
needs_trial = pytest.mark.skipif(not os.path.exists(os.path.join(TRIAL, "sections.jsonl")),
                                 reason="no dated library copy at " + TRIAL)


@pytest.fixture
def setups(monkeypatch):
    monkeypatch.delenv("JEV_SOURCES_SETUP", raising=False)
    sys.path.insert(0, SCRIPTS)
    sys.modules.pop("setups", None)
    import setups as S
    yield S
    sys.modules.pop("setups", None)


def _route_cli(q, **env):
    e = {k: v for k, v in os.environ.items() if k != "JEV_SOURCES_SETUP"}
    e.update(JEV_SOURCES_DATA=TRIAL, JEV_LOG="off", JEV_CHECK="off", **env)
    e.pop("JEV_SEMANTIC", None)
    return subprocess.run([sys.executable, os.path.join(SCRIPTS, "route.py"), q], capture_output=True, text=True, env=e)


@needs_trial
def test_switch_unset_output_unchanged(setups):
    """No setup named runs today's routing: the same printout as the setup named `today`."""
    assert setups.active() == frozenset()
    for q in ("Is there a cap on how many questions I can put in one call?",
              "What happens if I exceed my requests-per-minute allowance, and how big can my input be?"):
        unset, today = _route_cli(q), _route_cli(q, JEV_SOURCES_SETUP="today")
        assert unset.returncode == 0 and "semantic: on" in unset.stdout
        assert (unset.stdout, unset.stderr) == (today.stdout, today.stderr)


def test_pair_turns_both_on(setups, monkeypatch):
    monkeypatch.setattr(setups, "KNOWN", ("today", "picks-12", "cap-24k"))
    monkeypatch.setenv("JEV_SOURCES_SETUP", "picks-12+cap-24k")
    assert setups.active() == frozenset({"picks-12", "cap-24k"})
    assert setups.on("picks-12") and setups.on("cap-24k") and not setups.on("today")


def test_unknown_setup_name_exits(setups, monkeypatch):
    """A typo must not run today's routing unnoticed: the run stops and names what it did not know."""
    monkeypatch.setenv("JEV_SOURCES_SETUP", "pikcs-12")
    with pytest.raises(SystemExit) as e:
        setups.active()
    assert "pikcs-12" in str(e.value.code)
    r = _route_cli("Is there a cap on how many questions I can put in one call?", JEV_SOURCES_SETUP="pikcs-12")
    assert r.returncode != 0 and "pikcs-12" in r.stderr and r.stdout == ""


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
