"""The four changes that make the default path (the larger page budget, the code-name lookup, the topic map for every
page, every listed section read in full) work in one bundle, and an unknown or retired setup name stops routing. The cases
use invented libraries, so they run anywhere."""
import json, os, re, sys

import pytest

CODE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(CODE, "scripts")
FILLERS = 8  # more keyword matches than the six the keyword list keeps, so the SDK section is not among them


def _fresh(monkeypatch, data, code_dir=None):
    """route and jev imported against the library `data`; `code_dir` holds the topics.json and synonyms.json route reads."""
    monkeypatch.setenv("JEV_SOURCES_DATA", str(data))
    monkeypatch.setenv("JEV_SEMANTIC", "off")
    sys.path.insert(0, SCRIPTS)
    for m in ("route", "jev", "read", "paths", "semantic", "applicability", "usage_log"):
        sys.modules.pop(m, None)
    import route, jev
    if code_dir is not None:
        monkeypatch.setattr(route, "CODE_DIR", str(code_dir))
    return route, jev


def _library(tmp_path, pages, kinds=None, tokens=None):
    """An invented library from {path: markdown}: one section per heading, tokens per id (default 50)."""
    data = tmp_path / "lib"
    (data / "docs").mkdir(parents=True, exist_ok=True)
    rows = []
    for p, body in pages.items():
        (data / p).write_text(body)
        lines = body.split("\n")
        heads = [i for i, l in enumerate(lines) if l.startswith("#")]
        for n, i in enumerate(heads):
            h = lines[i].lstrip("#")
            sid = "%s#%d" % (p[:-3], n)
            rows.append(dict(id=sid, path=p, heading=h.strip(), level=len(lines[i]) - len(h), line_start=i + 1,
                             line_end=heads[n + 1] if n + 1 < len(heads) else len(lines),
                             kind=(kinds or {}).get(p, "reference"), tokens=(tokens or {}).get(sid, 50),
                             file_caveats=[], captions=[]))
    (data / "sections.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    return data, rows


def _code_dir(tmp_path, topics):
    d = tmp_path / "code"
    d.mkdir(exist_ok=True)
    (d / "topics.json").write_text(json.dumps({"topics": topics}))
    (d / "synonyms.json").write_text("{}")
    return d


Q = "widget gear request id gadget request_id"


def _four(tmp_path):
    """One library where every effect applies to Q: eight pages match the words (the first three at 3,000 tokens, a
    keyword pick large enough to have been a pointer), a page only the topic map names, and an SDK page whose one
    heading is the identifier request_id."""
    pages = {"docs/f%d.md" % k: "# Widget gear %d\n\nwidget gear request id\n" % k for k in range(FILLERS)}
    pages["docs/gadget.md"] = "# Gadget notes\n\nnothing else\n"
    pages["docs/sdk__python__client.md"] = "# request_id\n\nthe value\n"
    big = {"docs/f%d#0" % k: 3000 for k in range(5)}
    big["docs/gadget#0"] = 2000
    data, rows = _library(tmp_path, pages, kinds={"docs/sdk__python__client.md": "sdk"}, tokens=big)
    topics = [{"name": "gadget (page: docs/gadget.md)", "match": "gadget", "paths": ["docs/gadget.md"]}]
    return data, rows, _code_dir(tmp_path, topics)


def _built_topics(data):
    """The topic entries build_topic_map writes for the invented library `data`, no hand-kept entry (the whole map is
    built, as it is for the real library)."""
    import build_topic_map
    return build_topic_map.build(str(data), {"topics": []})["topics"]


def test_the_four_compose(tmp_path, monkeypatch):
    """The lookup adds a section, a topic entry built for an uncovered page fires, and the default 24,000 cap holds it
    all: all in one bundle, and trace mode reproduces the plain call's printed and unread sections."""
    data, rows, _ = _four(tmp_path)
    R, J = _fresh(monkeypatch, data)
    code = _code_dir(tmp_path, _built_topics(data))
    monkeypatch.setattr(R, "CODE_DIR", str(code))
    res = R.route(Q)
    assert [d["id"] for d in res["definitions"] if d.get("by") == "identifier"] == ["docs/sdk__python__client#0"]
    gadget = [n for n in res["topics"] if n.endswith("(page: docs/gadget.md)")]
    assert gadget == ["Gadget notes (page: docs/gadget.md)"]
    assert "docs/gadget#0" in {s["id"] for s in res["sections"]}
    b = J.bundle([Q], log=False)
    assert "docs/sdk__python__client#0" in b["read_ids"] and "docs/gadget#0" in b["read_ids"]
    assert b["not_read"] == []  # under the default cap
    t = J.bundle([Q], log=False, trace=True)
    assert {i for i, w in t["trace"]["cap"].items() if w == "printed"} == set(b["read_ids"])
    assert t["read_ids"] == b["read_ids"] and t["not_read"] == b["not_read"]


def test_setup_variable_empty_is_unset(tmp_path, monkeypatch):
    """JEV_SOURCES_SETUP (the v3 switch, setups.py) set empty gives what the unset variable gives."""
    data, rows, code = _four(tmp_path)
    monkeypatch.delenv("JEV_SOURCES_SETUP", raising=False)
    R, J = _fresh(monkeypatch, data, code)
    unset = (json.dumps(R.route(Q)), json.dumps(J.bundle([Q], log=False)))
    monkeypatch.setenv("JEV_SOURCES_SETUP", "")
    R, J = _fresh(monkeypatch, data, code)
    assert (json.dumps(R.route(Q)), json.dumps(J.bundle([Q], log=False))) == unset


@pytest.mark.parametrize("value", ["fused", "nonsense", "cap-24k+symbols"])
def test_retired_or_unknown_setup_stops(tmp_path, monkeypatch, value):
    """December's trial names and typos are not v3 switches: routing stops and names them, never runs unnoticed."""
    data, rows, code = _four(tmp_path)
    monkeypatch.setenv("JEV_SOURCES_SETUP", value)
    R, J = _fresh(monkeypatch, data, code)
    with pytest.raises(SystemExit) as e:
        R.route(Q)
    assert value.split("+")[0] in str(e.value.code)


def test_setup_switch_read_by_setups_only():
    """Under jev-sources/ outside tests/, only setups.py names the variable; the scripts that turn switches into
    behavior import setups."""
    assert os.path.exists(os.path.join(SCRIPTS, "setups.py"))
    bad = []
    for root, dirs, files in os.walk(CODE):
        dirs[:] = [d for d in dirs if d not in ("tests", "docs", "cookbooks", "__pycache__", ".git")]
        for f in files:
            if not f.endswith((".py", ".md", ".sh", ".json", ".txt")) or f == "setups.py":
                continue
            rel = os.path.relpath(os.path.join(root, f), CODE)
            for n, line in enumerate(open(os.path.join(root, f), encoding="utf-8"), 1):
                if "JEV_SOURCES_SETUP" in line:
                    bad.append(f"{rel}:{n}: {line.strip()[:100]}")
    assert not bad, "\n".join(bad)


def test_identifier_step_adds_up_to_two_sections_for_each_code_name(tmp_path, monkeypatch):
    """The 2 is per code name, not per question: request_id is a heading in three SDK pages (two are added) and api_key
    in one, so a question naming both lists three sections by the identifier step."""
    pages = {"docs/f%d.md" % k: "# Widget gear %d\n\nwidget gear request id api key\n" % k for k in range(FILLERS)}
    pages["docs/sdk__python__client.md"] = "# request_id\n\nthe value\n\n# api_key\n\nthe key\n"
    pages["docs/sdk__javascript__client.md"] = "# requestId\n\nthe value\n"
    pages["docs/sdk__python__other.md"] = "# request_id\n\nthe value\n"
    data, _ = _library(tmp_path, pages, kinds={p: "sdk" for p in pages if "sdk__" in p})
    R, _ = _fresh(monkeypatch, data, _code_dir(tmp_path, []))
    res = R.route("widget gear request id request_id api_key")
    by_ident = [d["heading"] for d in res["definitions"] if d.get("by") == "identifier"]
    assert len(by_ident) == 3 and len(by_ident) > R.ident_lookup.__defaults__[0]
    assert sum(h.lower().replace("_", "") == "requestid" for h in by_ident) == 2 and "api_key" in by_ident


def test_a_topic_naming_three_sections_of_one_page_lists_three(tmp_path, monkeypatch):
    """Topic sections come first and carry no per-page count: a topic that names three sections of one page lists all three."""
    data, _ = _library(tmp_path, {"docs/g.md": "# Alpha\n\na\n\n# Beta\n\nb\n\n# Gamma\n\nc\n"})
    topics = [{"name": "g", "match": "gadget", "paths": ["docs/g.md#Alpha", "docs/g.md#Beta", "docs/g.md#Gamma"]}]
    R, _ = _fresh(monkeypatch, data, _code_dir(tmp_path, topics))
    assert [s["heading"] for s in R.route("gadget")["sections"]] == ["Alpha", "Beta", "Gamma"]


@pytest.mark.parametrize("n_topics,listed", [(0, 6), (1, 7), (2, 8), (3, 8), (4, 8)])
def test_keyword_picks_are_cut_to_eight_less_the_topic_sections(tmp_path, monkeypatch, n_topics, listed):
    """With eight keyword matches, the list holds the six keyword picks and the topic sections up to eight in all:
    keyword picks give up room only past two topic sections."""
    pages = {"docs/f%d.md" % k: "# Widget gear %d\n\nwidget gear\n" % k for k in range(8)}
    pages.update({"docs/t%d.md" % k: "# Notes\n\nnothing\n" for k in range(n_topics)})
    data, _ = _library(tmp_path, pages)
    topics = [{"name": "t%d" % k, "match": "topicword%d" % k, "paths": ["docs/t%d.md" % k]} for k in range(n_topics)]
    R, _ = _fresh(monkeypatch, data, _code_dir(tmp_path, topics))
    res = R.route("widget gear " + " ".join("topicword%d" % k for k in range(n_topics)))
    assert len(res["sections"]) == listed
    assert sum(1 for s in res["sections"] if s["id"].startswith("docs/t")) == n_topics


def _says(doc, phrase):
    """Whether `doc` holds the whole phrase: a number inside a longer one (0.3 in 0.35, 2 in 12) does not count."""
    return re.search(r"(?<![\w.,])" + re.escape(phrase) + r"(?![\w])", doc) is not None


def test_says_matches_whole_phrases_only():
    assert _says("at similarity 0.35 or more", "similarity 0.35 or more")
    assert not _says("at similarity 0.35 or more", "similarity 0.3 or more")
    assert not _says("holds 12 sections", "2 sections")


def test_route_docstring_states_the_counts_the_code_uses(monkeypatch):
    """route.py's docstring names each count the code has now as a whole phrase, taken here from the code: the
    per-page count belongs to keyword picks and meaning additions, the topic sections carry none, the keyword picks
    are cut to the limit less 2 less the topic sections, the identifier step adds up to `add` per code name; and the
    docstring names no trial or switch and no depth but READ FULL."""
    import inspect
    monkeypatch.setenv("JEV_SEMANTIC", "off")
    sys.path.insert(0, SCRIPTS)
    for m in ("route", "jev"):
        sys.modules.pop(m, None)
    import route, jev
    doc = " ".join(route.__doc__.split())
    monkeypatch.delenv("JEV_SOURCES_SETUP", raising=False)
    limit, per_page, _ = route.limits()  # the defaults with no switch on
    add = inspect.signature(route.ident_lookup).parameters["add"].default
    for want in (f"holds at most {limit} sections",
                 "topics.json (every library page)",
                 "each page it names adds its best-scoring section, unless an earlier matched topic already listed a section of that page",
                 "with no limit per page",
                 f"at most {per_page} per page and at most {max(1, limit - 4)} in all",
                 f"cut to {limit - 2} less the number of topic sections",
                 f"up to {route.SEM_ADD} more by meaning",
                 f"similarity {route.SEM_FLOOR} or more",
                 f"up to {add} sections for each code name",
                 f"{jev.CAP:,}-token cap", "READ FULL"):
        assert _says(doc, want), want
    assert not re.search(r"trial|switch|setup|JEV_SOURCES_SETUP|how deeply|in all, at most", doc, re.I)


def test_route_docstring_says_what_a_top_entry_adds(monkeypatch):
    """When topics.json has an entry with `top`, route.py's docstring says it adds up to that many sections, the ones
    densest in the topic's words."""
    monkeypatch.setenv("JEV_SEMANTIC", "off")
    sys.path.insert(0, SCRIPTS)
    sys.modules.pop("route", None)
    import route
    topics = json.load(open(os.path.join(CODE, "topics.json"), encoding="utf-8"))["topics"]
    if any("top" in t for t in topics):
        doc = " ".join(route.__doc__.split())
        assert _says(doc, "entries with `top` add up to that many sections densest in the topic's words")


def test_route_docstring_says_where_leftover_sections_go(monkeypatch):
    """What does not fit the cap is all or nothing: when the leftovers total at most a third of the cap they are listed
    NOT YET READ for this session; past that they all go to readers. The docstring says so, with the label and the
    share jev.py uses."""
    monkeypatch.setenv("JEV_SEMANTIC", "off")
    sys.path.insert(0, SCRIPTS)
    for m in ("route", "jev"):
        sys.modules.pop(m, None)
    import route
    jev_src = open(os.path.join(SCRIPTS, "jev.py"), encoding="utf-8").read()
    assert "NOT YET READ" in jev_src and re.search(r"3 \* sum\(s\[\"tokens\"\] for s in not_read\) > cap", jev_src)
    doc = " ".join(route.__doc__.split())
    assert _says(doc, "When the leftovers total at most a third of the cap, they are listed as NOT YET READ for this session to read; past that, they all go to readers")
    assert "listed for a reader" not in doc
