"""The identifier step: an identifier-shaped word in the question (snake_case, camelCase, dotted or in backticks) that
names an SDK section's symbol adds that section to read in full (by: identifier), or finds it already listed (every listed section reads in full, so nothing is raised). Plain words never fire it. It runs on every route() call."""
import json, os, sys
import pytest

CODE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(CODE, "scripts")
from dated_library import TRIAL, needs_trial  # the dated library copy: JEV_SOURCES_TEST_LIBRARY

ADDS = "What does the requestId property hold on an error in javascript?"   # two requestId sections, not routed
RAISES = "What does fromResponse do in the javascript client?"              # two fromResponse() sections already routed
PLAIN = "What does the status field mean?"                                  # `status` is a symbol, but a plain word
EARLIER = ("id", "kw_score", "kw_rank", "kw_loss", "similarity", "meaning_rank", "meaning_loss", "topic_hit")


@pytest.fixture
def mods(monkeypatch):
    import numpy, model2vec  # noqa: F401  a missing one would turn meaning matching off: fail, never skip
    monkeypatch.setenv("JEV_SOURCES_DATA", TRIAL)
    monkeypatch.delenv("JEV_SEMANTIC", raising=False)
    sys.path.insert(0, SCRIPTS)
    import route, jev
    return route, jev, monkeypatch


def by_ident(res):
    return [d for d in res["definitions"] if d.get("by") == "identifier"]


def without_step(route, mp, q, trace=False):
    """The same call with the identifier step finding nothing: what routing gave before the step existed."""
    with mp.context() as m:
        m.setattr(route, "ident_lookup", lambda q, rows, add=2: ([], []))
        return route.route(q, trace=trace)


@needs_trial
def test_identifier_adds_its_section_in_full(mods):
    route, _, mp = mods
    res = route.route(ADDS)
    assert res["semantic"] == "on"
    added = by_ident(res)
    assert added and all(d["depth"] == "READ FULL" and d["kind"] == "sdk" and d["heading"] == "requestId" for d in added)
    assert not {d["id"] for d in added} & {s["id"] for s in res["sections"]}
    assert by_ident(without_step(route, mp, ADDS)) == []


@needs_trial
def test_identifier_lists_a_routed_section_under_full_reads(mods):
    """Every routed section already reads in full, so the lookup finds the section it chooses listed: it prints
    READ FULL once, nothing is raised, and the trace entry says `listed`."""
    route, jev, mp = mods
    res = route.route(RAISES, trace=True)
    listed = [i for i, e in {e["id"]: e for e in res["trace"]}.items() if e["identifier"] == "listed"]
    assert listed and all(s["depth"] == "READ FULL" for s in res["sections"])
    assert [s["id"] for s in res["sections"]] == [s["id"] for s in without_step(route, mp, RAISES)["sections"]]
    assert set(listed) <= {s["id"] for s in res["sections"]}
    assert {e["identifier"] for e in res["trace"]} <= {None, "picked", "listed", "outranked"}
    assert not by_ident(res) or not {d["id"] for d in by_ident(res)} & set(listed)  # added once, never twice
    printed = jev.bundle([RAISES], log=False)["read_ids"]
    assert all(printed.count(i) == 1 for i in listed)


@needs_trial
def test_plain_word_never_fires(mods):
    route, _, mp = mods
    off = without_step(route, mp, PLAIN)
    res = route.route(PLAIN, trace=True)
    assert by_ident(res) == []
    assert all(e["identifier"] is None for e in res["trace"])
    assert json.dumps({k: v for k, v in res.items() if k != "trace"}) == json.dumps(off)


@needs_trial
def test_bundle_prints_the_identifier_sections(mods):
    _, jev, _ = mods
    route_res = sys.modules["route"].route(ADDS)
    b = jev.bundle([ADDS], log=False)
    added = {d["id"] for d in by_ident(route_res)}
    assert added and added <= set(b["read_ids"])


@needs_trial
def test_trace_records_the_identifier_step(mods):
    """The trace names the step (identifier: picked or listed), depth is as printed, and every earlier loss point is
    the one the trace records without the step."""
    route, jev, mp = mods
    before = {q: {e["id"]: e for e in without_step(route, mp, q, trace=True)["trace"]} for q in (ADDS, RAISES, PLAIN)}
    for q in (ADDS, RAISES, PLAIN):
        res = route.route(q, trace=True)
        after = {e["id"]: e for e in res["trace"]}
        assert all("identifier" in e for e in after.values())
        assert list(after) == list(before[q])
        for i, e in after.items():
            assert {k: e[k] for k in EARLIER} == {k: before[q][i][k] for k in EARLIER}, (q, i)
        listed = {s["id"]: s["depth"] for s in res["sections"] + res["definitions"]}
        assert {i: e["depth"] for i, e in after.items() if e["depth"]} == listed
        added = {d["id"] for d in by_ident(res)}
        assert {i for i, e in after.items() if e["identifier"] == "picked"} == added
        assert not {i for i, e in after.items() if e["identifier"] not in (None, "picked", "listed", "outranked")}
        listed_ids = {i for i, e in after.items() if e["identifier"] == "listed"}
        if q == ADDS:
            assert added
        if q == RAISES:
            assert listed_ids
        if q == PLAIN:
            assert all(e["identifier"] is None for e in after.values())


@needs_trial
def test_trace_leaves_output_unchanged(mods):
    route, jev, _ = mods
    for q in (ADDS, RAISES, PLAIN):
        plain, traced = route.route(q), route.route(q, trace=True)
        assert (q != ADDS) or by_ident(plain)  # the step is on: the added section is in the output both ways
        assert json.dumps(plain) == json.dumps({k: v for k, v in traced.items() if k != "trace"}), q
        bp, bt = jev.bundle([q], log=False), jev.bundle([q], log=False, trace=True)
        assert json.dumps(bp) == json.dumps({k: v for k, v in bt.items() if k != "trace"}), q


def _sdk_row(i, path, heading):
    return {"id": f"{path[:-3]}#{i}", "path": path, "level": 3, "heading": heading, "kind": "sdk"}


def test_snake_and_camel_spellings_pick_each_other():
    """A snake_case word picks a camelCase heading and a camelCase word a snake_case one (the Python and JavaScript
    spellings of one name). Invented rows: each name has one section, in the other spelling only."""
    sys.path.insert(0, SCRIPTS)
    import route
    rows = [_sdk_row(1, "docs/sdk__javascript__api__classes__Gadget.md", "requestId"),
            _sdk_row(2, "docs/sdk__python__api__clients__sync.md", "max\\_retries")]
    chosen, _ = route.ident_lookup("What does request_id hold?", rows)
    assert [r["id"] for r in chosen] == ["docs/sdk__javascript__api__classes__Gadget#1"]
    chosen, _ = route.ident_lookup("What does maxRetries do?", rows)
    assert [r["id"] for r in chosen] == ["docs/sdk__python__api__clients__sync#2"]


def test_no_other_trial_code_came_over():
    """The rejected trials (fused, merge, tuned) left no code in route.py: fuse() called an undefined FUSE_K.
    It reads route.py's text only, so it runs where numpy and model2vec are not installed, as on CI."""
    import ast
    text = open(os.path.join(SCRIPTS, "route.py")).read()
    names = set()
    for node in ast.walk(ast.parse(text)):
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            names.add(node.id)
        elif isinstance(node, ast.alias):
            names.add(node.asname or node.name.split(".")[-1])
    assert "fuse" not in names
    for name in ("FUSE_K", "_fused_entry", "unit_of", "config_file"):
        assert name not in text, name


@needs_trial
def test_trace_labels_outranked_candidates(mods):
    """On the ADDS question, the same-named sections the lookup did not choose are labelled outranked: each is a
    candidate of ident_lookup, and none is one the step chose or added."""
    route, _, _ = mods
    rows, _ = route.load()
    chosen, cands = route.ident_lookup(ADDS, rows)
    outranked = {e["id"] for e in route.route(ADDS, trace=True)["trace"] if e["identifier"] == "outranked"}
    assert outranked
    cand_ids = {r["id"] for r in cands}
    assert outranked <= cand_ids
    assert not outranked & {r["id"] for r in chosen}
    assert not outranked & {d["id"] for d in by_ident(route.route(ADDS))}


def test_trace_docstring_lists_the_identifier_labels_the_code_produces():
    """The labels route.py's trace docstring names for the identifier step are the labels the code assigns."""
    import re
    src = open(os.path.join(SCRIPTS, "route.py"), encoding="utf-8").read()
    made = {m for line in src.splitlines() if re.match(r"\s*(ident\[|ident\.update)", line)
            for m in re.findall(r'(?:\]\s*=|:)\s*"([a-z]+)"', line)}
    doc = " ".join(src.split("def trace_entries")[1].split('"""')[1].split())
    sentence = doc.split("identifier, the step after the definitions:")[1].split("A section this step adds")[0]
    named = set(re.findall(r"(?:^|, |: )(\w+) \(", sentence.replace(" null when", ", null (").strip()))
    named.discard("null")
    assert named == made, (named, made)
    # every listed section already reads in full, so no label can mean "raised to READ FULL"
    assert made == {"picked", "listed", "outranked"}, made
