"""Trace mode: route.route(..., trace=True) and jev.bundle(..., trace=True) record how far every library section got,
and change nothing else. The cases are real questions on the dated library copy the eval runs on."""
import json, os, sys
import pytest

CODE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(CODE, "scripts")
TRIAL = os.path.expanduser("~/.claude/jev-sources-trials/library-2026-11-29")
pytestmark = pytest.mark.skipif(not os.path.exists(os.path.join(TRIAL, "sections.jsonl")),
                                reason="no dated library copy at " + TRIAL)
QUESTIONS = [p["q"] for f in ("paraphrases.json", "release_questions.json")
             for p in json.load(open(os.path.join(CODE, "tests", f), encoding="utf-8"))]
FIELDS = {"id", "kw_score", "kw_rank", "kw_loss", "similarity", "meaning_rank", "meaning_loss", "topic_hit", "depth"}


@pytest.fixture
def mods(monkeypatch):
    """route and jev against the dated copy, read only, with meaning matching on (numpy and model2vec importable)."""
    import numpy, model2vec  # noqa: F401  a missing one would turn meaning matching off: fail, never skip
    monkeypatch.setenv("JEV_SOURCES_DATA", TRIAL)
    monkeypatch.delenv("JEV_SEMANTIC", raising=False)
    monkeypatch.delenv("JEV_SOURCES_SETUP", raising=False)
    sys.path.insert(0, SCRIPTS)
    import route, jev
    return route, jev


def entries(res):
    tr = res["trace"]
    assert res["semantic"] == "on", res["semantic"]
    return {e["id"]: e for e in tr}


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


def test_topic_fill_recorded(mods):
    """A keyword pick cut when the topic sections filled the list."""
    route, _ = mods
    res = route.route("Is there a cap on how many questions I can put in one call?", trace=True)
    tr = entries(res)
    e = tr["docs/concepts__how-to-build-with-system-one#9"]
    assert e["kw_loss"] == "topic_fill" and e["kw_rank"] <= 6 and e["depth"] is None
    assert res["topics"] and sum(x["topic_hit"] for x in tr.values()) >= 1
    assert all(x["kw_loss"] == "picked" for x in tr.values() if x["topic_hit"] and x["depth"])


def test_page_cap_both_branches(mods):
    """The 2-per-page limit, at the keyword picks and again at meaning matching."""
    route, _ = mods
    res = route.route("What happens if I exceed my requests-per-minute allowance, and how big can my input be?", trace=True)
    tr = entries(res)
    assert tr["docs/models#3"]["kw_loss"] == "keyword_page_cap" and tr["docs/models#3"]["depth"] is None
    m = tr["docs/models#2"]
    assert m["meaning_loss"] == "meaning_page_cap" and m["similarity"] >= route.SEM_FLOOR and m["depth"] is None


def test_pointer_unless_limiting_word(mods):
    """A meaning pick is named without text (EXTRACT) unless the question has a limiting word."""
    route, _ = mods
    plain = entries(route.route("Will adding more checks to one request slow down the response noticeably?", trace=True))
    limit = entries(route.route("Is there a cap on how many questions I can put in one call?", trace=True))
    plain_m = [e for e in plain.values() if e["meaning_loss"] == "picked"]
    limit_m = [e for e in limit.values() if e["meaning_loss"] == "picked"]
    assert len(plain_m) == len(limit_m) == route.SEM_ADD
    assert all(e["depth"] == "EXTRACT" and e["kw_loss"] != "picked" for e in plain_m)
    assert all(e["depth"] == "READ FULL" for e in limit_m)


def test_token_cap_in_bundle(mods):
    """Sections picked to read in full but past the bundle cap are marked not_read; the rest printed or extract."""
    _, jev = mods
    release = [p["q"] for p in json.load(open(os.path.join(CODE, "tests", "release_questions.json"), encoding="utf-8"))]
    qs = release[:4]  # four image sub-questions: the 400 error, attaching, uploading, placement
    b = jev.bundle(qs, log=False, trace=True)
    t = b["trace"]
    assert [c["question"] for c in t["calls"]] == qs and all(c["semantic"] == "on" for c in t["calls"])
    assert b["not_read"], "the four questions should overflow the 12,000-token cap"
    want = {**{i: "printed" for i in b["read_ids"]}, **{s["id"]: "not_read" for s in b["not_read"]},
            **{s["id"]: "extract" for s in b["extract"]}}
    assert t["cap"] == want
    for s in b["not_read"]:  # picked to read in full in some call
        assert any(e["id"] == s["id"] and e["depth"] == "READ FULL" for c in t["calls"] for e in c["trace"])
