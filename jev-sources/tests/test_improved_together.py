"""The four changes that make the default path (the larger page budget, the code-name lookup, the topic map for every
page, every listed section read in full) work in one bundle, and the retired trial switch changes nothing. The cases
use invented libraries, so they run anywhere."""
import json, os, sys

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
    pages["docs/gadget.md"] = "# Notes\n\nnothing else\n"
    pages["docs/sdk__python__client.md"] = "# request_id\n\nthe value\n"
    big = {"docs/f%d#0" % k: 3000 for k in range(5)}
    big["docs/gadget#0"] = 2000
    data, rows = _library(tmp_path, pages, kinds={"docs/sdk__python__client.md": "sdk"}, tokens=big)
    topics = [{"name": "gadget (page: docs/gadget.md)", "match": "gadget", "paths": ["docs/gadget.md"]}]
    return data, rows, _code_dir(tmp_path, topics)


def test_the_four_compose(tmp_path, monkeypatch):
    """The lookup adds a section, a new map entry fires, a large keyword pick reads in full, and the bundle needs more than
    12,000 tokens: all four show in one bundle, and trace mode reproduces the plain call's printed and pointed sections."""
    data, rows, code = _four(tmp_path)
    R, J = _fresh(monkeypatch, data, code)
    res = R.route(Q)
    assert [d["id"] for d in res["definitions"] if d.get("by") == "identifier"] == ["docs/sdk__python__client#0"]
    assert res["topics"] == ["gadget (page: docs/gadget.md)"]
    assert "docs/gadget#0" in {s["id"] for s in res["sections"]}
    big = [s for s in res["sections"] if s["tokens"] > 2500 and s["by"] == "keyword"]
    assert big and all(s["depth"] == "READ FULL" for s in res["sections"])
    b = J.bundle([Q], log=False)
    assert b["extract"] == [] and b["not_read"] == []
    assert "docs/sdk__python__client#0" in b["read_ids"] and "docs/gadget#0" in b["read_ids"]
    assert all(s["id"] in b["read_ids"] for s in big)
    tokens = {r["id"]: r["tokens"] for r in rows}
    assert sum(tokens[i] for i in b["read_ids"]) > 12000  # past the old cap: the default cap prints it all
    t = J.bundle([Q], log=False, trace=True)
    assert {i for i, w in t["trace"]["cap"].items() if w == "printed"} == set(b["read_ids"])
    assert {i for i, w in t["trace"]["cap"].items() if w == "extract"} == set()
    assert t["read_ids"] == b["read_ids"] and t["extract"] == b["extract"] and t["not_read"] == b["not_read"]


@pytest.mark.parametrize("value", ["fused", "nonsense", "cap-24k+symbols", ""])
def test_setup_variable_ignored(tmp_path, monkeypatch, value):
    """JEV_SOURCES_SETUP, the retired trial switch, is read by nothing: any value gives what the unset variable gives."""
    data, rows, code = _four(tmp_path)
    monkeypatch.delenv("JEV_SOURCES_SETUP", raising=False)
    R, J = _fresh(monkeypatch, data, code)
    unset = (json.dumps(R.route(Q)), json.dumps(J.bundle([Q], log=False)))
    monkeypatch.setenv("JEV_SOURCES_SETUP", value)
    R, J = _fresh(monkeypatch, data, code)
    assert (json.dumps(R.route(Q)), json.dumps(J.bundle([Q], log=False))) == unset


def test_no_setup_switch_left_in_the_skill():
    """Nothing under jev-sources/ outside tests/ names a setup switch or its variable, and its module is gone."""
    assert not os.path.exists(os.path.join(SCRIPTS, "setups.py"))
    bad = []
    for root, dirs, files in os.walk(CODE):
        dirs[:] = [d for d in dirs if d not in ("tests", "docs", "cookbooks", "__pycache__", ".git")]
        for f in files:
            if not f.endswith((".py", ".md", ".sh", ".json", ".txt")):
                continue
            rel = os.path.relpath(os.path.join(root, f), CODE)
            for n, line in enumerate(open(os.path.join(root, f), encoding="utf-8"), 1):
                if "JEV_SOURCES_SETUP" in line or "setups" in line:
                    bad.append(f"{rel}:{n}: {line.strip()[:100]}")
    assert not bad, "\n".join(bad)


def test_route_docstring_states_the_counts_the_code_uses(monkeypatch):
    """route.py's docstring names each count the code has now, taken here from the code, and no trial or switch."""
    import inspect, re
    monkeypatch.setenv("JEV_SEMANTIC", "off")
    sys.path.insert(0, SCRIPTS)
    for m in ("route", "jev"):
        sys.modules.pop(m, None)
    import route, jev
    doc = " ".join(route.__doc__.split())
    sig = inspect.signature(route.route).parameters
    limit, per_page = sig["limit"].default, sig["per_page"].default
    add = inspect.signature(route.ident_lookup).parameters["add"].default
    n_topics = len(json.load(open(os.path.join(CODE, "topics.json"), encoding="utf-8"))["topics"])
    for want in (f"{limit} sections in all", f"{per_page} per page", f"{max(1, limit - 4)} keyword picks",
                 f"{route.SEM_ADD} more by meaning", f"{route.SEM_FLOOR}", f"{n_topics} entries", f"{add} sections",
                 f"{jev.CAP:,}-token", "READ FULL"):
        assert want in doc, want
    assert not re.search(r"trial|switch|setup|JEV_SOURCES_SETUP", doc, re.I)
