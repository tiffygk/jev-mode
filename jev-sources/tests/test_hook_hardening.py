"""Hook hardening against slow input and log growth. No decision changes; see the equality script kept with the fix."""
import json, os, subprocess, sys, tempfile, time
import pytest
H = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "hooks")
sys.path.insert(0, H)
import firing  # noqa: E402
from jev_terms import repo_chore  # noqa: E402


@pytest.mark.parametrize("ws", [" ", "\t"], ids=["spaces", "tabs"])
def test_long_whitespace_run_decides_fast(ws):
    t = "jev " + ws * 100_000
    start = time.perf_counter()
    firing.decide(t, firing.DEFAULT_RULE)
    repo_chore(t)
    assert time.perf_counter() - start < 0.5


@pytest.mark.parametrize("ws", [" ", "\t"], ids=["spaces", "tabs"])
def test_dispatch_hook_long_whitespace_run_is_fast(ws):
    tmp = tempfile.mkdtemp()
    e = {**os.environ, "JEV_SOURCES_DATA": tmp, "JEV_HOOK_LOG_DIR": tmp, "JEV_LOG": "off", "JEV_CHECK": "off"}
    payload = json.dumps({"tool_input": {"prompt": "jev " + ws * 100_000}})
    start = time.perf_counter()
    subprocess.run([sys.executable, f"{H}/jev-dispatch-check.py"], input=payload, capture_output=True, text=True, env=e, timeout=30)
    assert time.perf_counter() - start < 1.5  # includes interpreter start-up


def _size(data, *parts):
    p = os.path.join(str(data), *parts)
    if os.path.isdir(p):
        return sum(os.path.getsize(os.path.join(p, n)) for n in os.listdir(p))
    return os.path.getsize(p) if os.path.exists(p) else 0


def test_long_jev_name_adds_little_to_log_and_state(tmp_path):
    e = {**os.environ, "JEV_SOURCES_DATA": str(tmp_path), "JEV_HOOK_LOG_DIR": str(tmp_path), "JEV_LOG": "on", "JEV_CHECK": "off"}
    payload = {"prompt": "does jev_" + "a" * 300_000 + " call a Noul?", "session_id": "s1"}
    out = subprocess.run([sys.executable, f"{H}/jev-prompt-reminder.py"], input=json.dumps(payload), capture_output=True, text=True, env=e)
    assert "additionalContext" in out.stdout  # still fires, as before
    assert _size(tmp_path, "logs", "reminder.jsonl") < 2048
    assert _size(tmp_path, "logs", "reminder_state") < 2048
    rec = json.loads(open(os.path.join(str(tmp_path), "logs", "reminder.jsonl")).readline())
    assert all(len(w) <= 40 for w in rec["words"]) and len(rec["words"]) <= 10


def test_word_cap_helper_keeps_ten_words_of_forty_chars():
    from jev_terms import cap_words
    ws = [f"jev_{i}" + "x" * 100 for i in range(30)]
    capped = cap_words(ws)
    assert len(capped) == 10 and all(len(w) == 40 for w in capped)
    assert "cap_words" not in vars(firing)  # the firing rules don't use it; the hook and the state file do


def test_install_doc_names_the_word_cap_beside_the_rule_switch():
    from jev_terms import WORDS_CAP, WORD_CAP
    doc = open(os.path.join(os.path.dirname(H), "hooks", "install-hooks.md"), encoding="utf-8").read()
    line = next(l for l in doc.splitlines() if "JEV_FIRE_RULE" in l)
    assert f"at most {WORDS_CAP} Jev words of {WORD_CAP} characters" in line


# The splitter must cut exactly where the single regex it replaced did, newline blocks and all.
import random, re  # noqa: E402
from jev_terms import SPLIT  # noqa: E402
_OLD = re.compile(r"(?<=[.?!;:])\s+|\n+|,\s*(?:and\s+|then\s+|but\s+)?|"
                  r"\s+(?:and then|and|then|but|so that|so|& |after|before|once|when|until|while|if)\s+", re.I)


def test_split_matches_the_single_regex_on_whitespace_heavy_text():
    rng = random.Random(7)
    atoms = [" ", " ", "\n", "\t", "\r\n", "x", "ab", "and", "then", "so", "so that", "if", "&", ".", ",", ";", "but", "and then"]
    for _ in range(20000):
        t = "".join(rng.choice(atoms) for _ in range(rng.randint(0, 14)))
        assert SPLIT.split(t) == _OLD.split(t), repr(t)


def test_newline_then_word_separator_splits_as_before():
    assert SPLIT.split("do x\n and then y") == _OLD.split("do x\n and then y") == ["do x", "", "y"]


def test_mixed_newline_and_space_run_is_fast():
    t = "jev " + " \n" * 50_000
    start = time.perf_counter()
    SPLIT.split(t)
    assert time.perf_counter() - start < 0.5
