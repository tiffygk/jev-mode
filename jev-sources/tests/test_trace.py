"""Trace mode: route.route(..., trace=True) and jev.bundle(..., trace=True) record how far every library section got,
and change nothing else. The cases are real questions on the dated library copy the eval runs on."""
import json, os, re, shlex, subprocess, sys
import pytest

CODE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(CODE, "scripts")
from dated_library import TRIAL, needs_trial  # the dated library copy: JEV_SOURCES_TEST_LIBRARY, else the default path
QUESTIONS = [p["q"] for f in ("paraphrases.json", "release_questions.json")
             for p in json.load(open(os.path.join(CODE, "tests", f), encoding="utf-8"))]
FIELDS = {"id", "kw_score", "kw_rank", "kw_loss", "similarity", "meaning_rank", "meaning_loss", "topic_hit", "depth", "identifier"}


@pytest.fixture
def mods(monkeypatch):
    """route and jev against the dated copy, read only, with meaning matching on (numpy and model2vec importable)."""
    import numpy, model2vec  # noqa: F401  a missing one would turn meaning matching off: fail, never skip
    monkeypatch.setenv("JEV_SOURCES_DATA", TRIAL)
    monkeypatch.delenv("JEV_SEMANTIC", raising=False)
    sys.path.insert(0, SCRIPTS)
    import route, jev
    return route, jev


def entries(res):
    tr = res["trace"]
    assert res["semantic"] == "on", res["semantic"]
    return {e["id"]: e for e in tr}


@needs_trial
def test_trace_leaves_output_unchanged(mods):
    route, jev = mods
    for q in QUESTIONS:
        plain, traced = route.route(q), route.route(q, trace=True)
        assert plain["semantic"] == "on"
        assert "trace" not in plain
        assert json.dumps(plain) == json.dumps({k: v for k, v in traced.items() if k != "trace"}), q
        bp, bt = jev.bundle([q], log=False), jev.bundle([q], log=False, trace=True)
        assert "trace" not in bp
        assert json.dumps(bp) == json.dumps({k: v for k, v in bt.items() if k != "trace"}), q


@needs_trial
def test_two_branches_recorded(mods):
    """A section the keyword cut and the meaning floor both stop: rank 9 by keywords, similarity 0.31."""
    route, _ = mods
    res = route.route("If the thing I'm looking for isn't in the photo, will the location question say so?", trace=True)
    tr = entries(res)
    assert len(tr) == len(route.load()[0]) and all(set(e) == FIELDS for e in tr.values())  # one entry per library section
    e = tr["docs/images#14"]
    assert e["kw_rank"] == 9 and abs(e["similarity"] - 0.31) < 0.01
    assert e["kw_loss"] == "keyword_cut" and e["meaning_loss"] == "meaning_floor"
    assert e["kw_score"] > 0 and e["meaning_rank"] > 2 and e["depth"] is None and e["topic_hit"] is False
    picked = [x for x in tr.values() if x["depth"]]
    assert {x["id"] for x in picked} == {s["id"] for s in res["sections"] + res["definitions"]}
    assert all(x["kw_loss"] == "picked" or x["meaning_loss"] == "picked" for x in picked)
    zero = [x for x in tr.values() if x["kw_score"] == 0]
    assert zero and all(x["kw_rank"] is None and x["kw_loss"] == "no_keyword_score" for x in zero)


@needs_trial
def test_topic_fill_recorded(mods):
    """A keyword pick cut when the topic sections filled the list."""
    route, _ = mods
    res = route.route("Is there a cap on how many questions I can put in one call?", trace=True)
    tr = entries(res)
    e = tr["docs/concepts__how-to-build-with-system-one#9"]
    assert e["kw_loss"] == "topic_fill" and e["kw_rank"] <= 6 and e["depth"] is None
    assert res["topics"] and sum(x["topic_hit"] for x in tr.values()) >= 1
    assert all(x["kw_loss"] == "picked" for x in tr.values() if x["topic_hit"] and x["depth"])


@needs_trial
def test_page_cap_both_branches(mods):
    """The 2-per-page limit, at the keyword picks and again at meaning matching."""
    route, _ = mods
    res = route.route("What happens if I exceed my requests-per-minute allowance, and how big can my input be?", trace=True)
    tr = entries(res)
    assert tr["docs/models#3"]["kw_loss"] == "keyword_page_cap" and tr["docs/models#3"]["depth"] is None
    m = tr["docs/models#2"]
    assert m["meaning_loss"] == "meaning_page_cap" and m["similarity"] >= route.SEM_FLOOR and m["depth"] is None


@needs_trial
def test_topic_limit_recorded(mods):
    """A section a matched topic named, cut because the topic sections alone passed the 10-section limit."""
    route, _ = mods
    res = route.route("How much cheaper and faster is it to bundle 13 questions in one request versus calling 13 times?", trace=True)
    tr = entries(res)
    assert sum(e["topic_hit"] for e in tr.values()) > 10
    e = tr["docs/primitives#8"]
    assert e["topic_hit"] and e["kw_loss"] == "topic_limit" and e["depth"] is None


TOPIC_LIMIT_Q = "which version alias, what rate limit, and is it too large per request in one call?"

PAGES = {  # an invented library: "widget too large" reaches every keyword label; TOPIC_LIMIT_Q names 11 topic sections
    "docs/models.md": "# Models\n\nversions listed\n## Context length\n\nwindow\n## Long context\n\nlong\n"
                      "## Current models\n\nlisted\n## Aliases\n\nnames\n## Rate limits\n\nper minute\n",
    "docs/primitives__noul.md": "# Structured instructions\n\nfields\n# Good practice: ask more than one question per request\n\nmany\n",
    "docs/concepts__state.md": "# Shape\n\ninput\n",
    "docs/api.md": "# Handling rate limits\n\nbackoff\n",
    "docs/model-jaggedness.md": "# Jaggedness\n\nuneven\n",
    "docs/primitives.md": "# How many questions you can ask\n\nsome\n",
    "docs/wmany.md": "# Wa\n\nwidget widget widget\n# Wb\n\nwidget widget widget\n# Wc\n\nwidget widget widget\n",
    **{f"docs/w{n}.md": f"# W{n}\n\nwidget gear\n" for n in range(1, 9)},
    "docs/other.md": "# Other\n\nnothing here\n",
}


def test_keyword_labels_on_an_invented_library(tmp_path, monkeypatch):
    """Runs anywhere: no library copy, no numpy (meaning matching off)."""
    data = tmp_path / "lib"
    (data / "docs").mkdir(parents=True)
    rows = []
    for p, body in PAGES.items():
        (data / p).write_text(body)
        lines = body.split("\n")
        heads = [i for i, l in enumerate(lines) if l.startswith("#")]
        for n, i in enumerate(heads):
            h = lines[i].lstrip("#")
            rows.append(dict(id="%s#%d" % (p[:-3], n), path=p, heading=h.strip(), level=len(lines[i]) - len(h),
                             line_start=i + 1, line_end=heads[n + 1] if n + 1 < len(heads) else len(lines), kind="reference", tokens=50))
    (data / "sections.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    monkeypatch.setenv("JEV_SOURCES_DATA", str(data))
    monkeypatch.setenv("JEV_SEMANTIC", "off")
    sys.path.insert(0, SCRIPTS)
    import route
    res = route.route("widget too large", trace=True)
    assert res["semantic"].startswith("off") and res["topics"] == ["size limits"]
    tr = {e["id"]: e for e in res["trace"]}
    assert len(tr) == len(rows)
    assert all(e["similarity"] is None and e["meaning_rank"] is None and e["meaning_loss"] is None for e in tr.values())
    kw = {i: e["kw_loss"] for i, e in tr.items()}
    assert kw["docs/other#0"] == "no_keyword_score" and tr["docs/other#0"]["kw_rank"] is None
    assert kw["docs/wmany#2"] == "keyword_page_cap"
    assert {i for i, l in kw.items() if l == "topic_fill"} == {"docs/w2#0", "docs/w3#0", "docs/w4#0"}
    assert {i for i, l in kw.items() if l == "keyword_cut"} == {f"docs/w{n}#0" for n in range(5, 9)}
    assert {i for i, e in tr.items() if e["topic_hit"]} <= {i for i, l in kw.items() if l == "picked"}
    assert {i for i, e in tr.items() if e["depth"]} == {s["id"] for s in res["sections"] + res["definitions"]}
    # four topics name 11 sections (batching 3, model version 3 with its page's best section, Rate limits; size limits 4;
    # rate limits 1 more, docs/api#0, mapped last); the list holds 10
    res = route.route(TOPIC_LIMIT_Q, trace=True)
    tr = {e["id"]: e for e in res["trace"]}
    hit = [i for i, e in tr.items() if e["topic_hit"]]
    assert len(hit) > 10
    assert {i for i in hit if tr[i]["kw_loss"] == "topic_limit"} == {"docs/api#0"}
    assert tr["docs/api#0"]["kw_rank"] is not None and tr["docs/api#0"]["depth"] is None



@needs_trial
def test_meaning_picks_read_in_full_with_or_without_a_limiting_word(mods):
    """A meaning pick reads in full whether or not the question has a limiting word: no section is a pointer."""
    route, _ = mods
    plain = entries(route.route("Will adding more checks to one request slow down the response noticeably?", trace=True))
    limit = entries(route.route("Is there a cap on how many questions I can put in one call?", trace=True))
    plain_m = [e for e in plain.values() if e["meaning_loss"] == "picked"]
    limit_m = [e for e in limit.values() if e["meaning_loss"] == "picked"]
    assert len(plain_m) == len(limit_m) == route.SEM_ADD
    assert all(e["depth"] == "READ FULL" and e["kw_loss"] != "picked" for e in plain_m)
    assert all(e["depth"] == "READ FULL" for e in limit_m)


def read_command_ids(lines):
    """The whole section id on each printed read.py command line (quoted or not), never a part of one."""
    out = set()
    for l in lines:
        m = re.search(r"read\.py ('[^']*'|\S+)", l)  # the quoted id, or the bare one up to the first space
        if m:
            out.add(shlex.split(m.group(1))[0])
    return out


def test_read_command_ids_are_whole():
    """docs/models#2 is not printed when only docs/models#21 is."""
    lines = ["NOT YET READ (past the bundle cap; read it yourself): python3 /x/read.py 'docs/models#21'  # docs/models.md#Limits",
             "EXTRACT (claims from it are unverified until read in full): python3 /x/read.py 'docs/models#21'",
             "  python3 /x/read.py docs/models#21   # docs/models.md#Limits"]
    assert read_command_ids(lines) == {"docs/models#21"}
    assert "docs/models#2" not in read_command_ids(lines)


@needs_trial
def test_token_cap_in_bundle(mods):
    """Sections picked to read in full but past the bundle cap are marked not_read; the rest printed or extract."""
    _, jev = mods
    release = [p["q"] for p in json.load(open(os.path.join(CODE, "tests", "release_questions.json"), encoding="utf-8"))]
    qs = release[:4]  # four image sub-questions: the 400 error, attaching, uploading, placement
    b = jev.bundle(qs, log=False, trace=True, cap=12000)  # the old cap, passed so four questions overflow it
    t = b["trace"]
    assert [c["question"] for c in t["calls"]] == qs and all(c["semantic"] == "on" for c in t["calls"])
    assert b["not_read"], "the four questions should overflow the 12,000-token cap"
    printed = subprocess.run([sys.executable, os.path.join(SCRIPTS, "jev.py"), qs[0], *[a for q in qs[1:] for a in ("--also", q)], "--cap", "12000"],
                             capture_output=True, text=True, env=dict(os.environ, JEV_LOG="off", JEV_CHECK="off"),
                             check=True).stdout.split("\n")
    cap = t["cap"]
    want = {w: {i for i, x in cap.items() if x == w} for w in ("printed", "not_read", "extract")}
    extract = read_command_ids(l for l in printed if l.startswith("EXTRACT "))  # none: every listed section reads in full
    later = read_command_ids(l for l in printed if l.startswith("NOT YET READ ") or l.startswith("  python3 "))  # or a reader batch
    assert extract == want["extract"] == set()
    assert later == want["not_read"]
    assert sum(l.startswith("CITE AS: ") for l in printed) == len(want["printed"])  # one CITE AS line per printed section
    assert not want["printed"] & (extract | later)
    for s in b["not_read"]:  # picked to read in full in some call
        assert any(e["id"] == s["id"] and e["depth"] == "READ FULL" for c in t["calls"] for e in c["trace"])


def test_tests_read_the_dated_library_from_the_environment_variable(tmp_path):
    """JEV_SOURCES_TEST_LIBRARY, when set, is the dated library copy test_trace, test_symbols and test_map_full read; a
    missing folder skips them with a reason that names the variable."""
    code = ("import test_trace, test_symbols, test_map_full as m;"
            "print(test_trace.TRIAL, test_symbols.TRIAL, m.TRIAL);"
            "print(test_trace.needs_trial.kwargs['reason'])")
    env = {**os.environ, "JEV_SOURCES_TEST_LIBRARY": str(tmp_path / "nowhere")}
    out = subprocess.run([sys.executable, "-c", code], cwd=os.path.join(CODE, "tests"), env=env, capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    paths, reason = out.stdout.splitlines()
    assert paths.split() == [str(tmp_path / "nowhere")] * 3
    assert "JEV_SOURCES_TEST_LIBRARY" in reason
