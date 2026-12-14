"""Every section route.py lists reads in full: a section matched by meaning only, or a large keyword pick, prints
READ FULL like the rest, and no section is a pointer (EXTRACT). The keyword-or-meaning `by` field and the limiting-word
rule are unchanged; the depth no longer depends on them. The cases here use invented libraries, so they run anywhere."""
import json, os, re, sys

CODE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(CODE, "scripts")
REPO = os.path.dirname(CODE)


def _fresh(monkeypatch, data, semantic_off=True):
    """route and jev imported against `data`, with no v3 switch: these cases check today's full reads on invented
    libraries, and a back end prints its own list by design (its bundle is tested in test_rerank.py)."""
    monkeypatch.delenv("JEV_SOURCES_SETUP", raising=False)
    monkeypatch.setenv("JEV_SOURCES_DATA", str(data))
    if semantic_off:
        monkeypatch.setenv("JEV_SEMANTIC", "off")
    else:
        monkeypatch.delenv("JEV_SEMANTIC", raising=False)
    sys.path.insert(0, SCRIPTS)
    for m in ("route", "jev", "read", "paths", "semantic", "applicability", "usage_log"):
        sys.modules.pop(m, None)
    import route, jev
    return route, jev


def _invented(tmp_path, pages, tokens=None, kinds=None):
    """An invented library from {path: markdown}; one section per heading; tokens per id (default 50)."""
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
                             line_end=heads[n + 1] if n + 1 < len(heads) else len(lines), kind=(kinds or {}).get(p, "reference"),
                             tokens=(tokens or {}).get(sid, 50), file_caveats=[], captions=[]))
    (data / "sections.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    return data


Q = "widget gear"  # no limiting word
BIG = {"docs/big.md": "# Widget gear big\n\nwidget gear\n", "docs/small.md": "# Widget small\n\nwidget\n"}
SIX = {"docs/p%02d.md" % k: "# Widget gear page %d\n\nwidget gear\n" % k for k in range(6)}


def _trace(res):
    return {e["id"]: e for e in res["trace"]}


def test_every_listed_section_reads_in_full(tmp_path, monkeypatch):
    """A 3,000-token keyword pick (a pointer before) and a small one both print in full; nothing is an extract."""
    data = _invented(tmp_path, BIG, tokens={"docs/big#0": 3000})
    R, J = _fresh(monkeypatch, data)
    res = R.route(Q)
    assert {s["id"]: s["depth"] for s in res["sections"]} == {"docs/big#0": "READ FULL", "docs/small#0": "READ FULL"}
    b = J.bundle([Q], log=False)
    assert set(b["read_ids"]) == {"docs/big#0", "docs/small#0"}


def test_trace_reads_the_full_depth(tmp_path, monkeypatch):
    """No pointer loss point is left: the trace records READ FULL for the large pick, and the bundle's cap map prints it."""
    data = _invented(tmp_path, BIG, tokens={"docs/big#0": 3000})
    R, J = _fresh(monkeypatch, data)
    res = R.route(Q, trace=True)
    assert _trace(res)["docs/big#0"]["depth"] == "READ FULL"
    assert {i: e["depth"] for i, e in _trace(res).items() if e["depth"]} == {s["id"]: s["depth"] for s in res["sections"]}
    assert J.bundle([Q], log=False, trace=True)["trace"]["cap"]["docs/big#0"] == "printed"


def test_full_reads_and_the_24000_cap_compose(tmp_path, monkeypatch):
    """Six 3,000-token picks (18,000 tokens) all print in full under the default cap; the old 12,000 cap, passed, holds four."""
    data = _invented(tmp_path, SIX, tokens={"docs/p%02d#0" % k: 3000 for k in range(6)})
    _, J = _fresh(monkeypatch, data)
    b = J.bundle([Q], log=False)
    assert len(b["read_ids"]) == 6
    assert len(J.bundle([Q], log=False, cap=12000)["read_ids"]) == 4


def test_full_reads_compose_with_the_other_three(tmp_path, monkeypatch):
    """Full reads beside the code-name lookup, the topic map and the 24,000 cap: eight keyword matches (the first five at
    3,000 tokens), a page only the topic map names and an SDK page whose heading is the code name. Every listed section
    prints READ FULL, nothing is an extract, and the bundle needs more than the old 12,000."""
    pages = {"docs/f%d.md" % k: "# Widget gear %d\n\nwidget gear request id\n" % k for k in range(8)}
    pages["docs/gadget.md"] = "# Notes\n\nnothing else\n"
    pages["docs/sdk__python__client.md"] = "# request_id\n\nthe value\n"
    tokens = {"docs/f%d#0" % k: 3000 for k in range(5)}
    tokens["docs/gadget#0"] = 2000
    data = _invented(tmp_path, pages, tokens=tokens, kinds={"docs/sdk__python__client.md": "sdk"})
    R, J = _fresh(monkeypatch, data)
    code = tmp_path / "code"
    code.mkdir()
    (code / "topics.json").write_text(json.dumps({"topics": [{"name": "gadget", "match": "gadget", "paths": ["docs/gadget.md"]}]}))
    (code / "synonyms.json").write_text("{}")
    monkeypatch.setattr(R, "CODE_DIR", str(code))
    q = "widget gear request id gadget request_id"
    res = R.route(q)
    listed = res["sections"] + res["definitions"]
    assert {"docs/gadget#0", "docs/sdk__python__client#0"} <= {s["id"] for s in listed}
    assert [s for s in res["sections"] if s["tokens"] > 2500 and s["by"] == "keyword"]  # a pick that was a pointer before
    assert all(s["depth"] == "READ FULL" for s in listed)
    b = J.bundle([q], log=False)
    assert b["not_read"] == []
    assert {s["id"] for s in listed} == set(b["read_ids"])
    assert sum(r["tokens"] for r in (json.loads(l) for l in open(data / "sections.jsonl")) if r["id"] in b["read_ids"]) > 12000


def test_trace_leaves_output_unchanged(tmp_path, monkeypatch):
    """With full reads, trace on and off give the same route and bundle (a large pick, a small one, six sections)."""
    for pages, tokens in ((BIG, {"docs/big#0": 3000}), (SIX, {"docs/p%02d#0" % k: 3000 for k in range(6)})):
        data = _invented(tmp_path / str(len(pages)), pages, tokens=tokens)
        R, J = _fresh(monkeypatch, data)
        plain, traced = R.route(Q), R.route(Q, trace=True)
        assert all(s["depth"] == "READ FULL" for s in plain["sections"])
        assert json.dumps(plain) == json.dumps({k: v for k, v in traced.items() if k != "trace"})
        bp, bt = J.bundle([Q], log=False), J.bundle([Q], log=False, trace=True)
        assert json.dumps(bp) == json.dumps({k: v for k, v in bt.items() if k != "trace"})


def test_meaning_pick_reads_in_full(tmp_path, monkeypatch):
    """A section added by meaning alone (no word of the question in it) is listed READ FULL, by "meaning", and the
    bundle reads it, even at 3,000 tokens. Meaning matching is on here, its scores supplied by the test."""
    pages = dict(BIG, **{"docs/other.md": "# Unrelated heading\n\nlorem ipsum\n"})
    data = _invented(tmp_path, pages, tokens={"docs/other#0": 3000})
    R, J = _fresh(monkeypatch, data, semantic_off=False)
    if R.semantic is None:
        import pytest
        pytest.skip("numpy unavailable: meaning matching cannot run")
    monkeypatch.setattr(R.semantic, "scores", lambda q, rows: ({r["id"]: (0.9 if r["id"] == "docs/other#0" else 0.0) for r in rows}, "on"))
    res = R.route(Q)
    assert res["semantic"] == "on"
    other = [s for s in res["sections"] if s["id"] == "docs/other#0"]
    assert other and other[0]["by"] == "meaning" and other[0]["depth"] == "READ FULL"
    assert "docs/other#0" in J.bundle([Q], log=False)["read_ids"]


# Lines that name EXTRACT for code that still handles an old ledger row or a read.py --extract, not for the reader.
# Each entry is the whole stripped line, and a file may carry exactly the count given, so a new line cannot hide in one.
# The two jev_terms.py lines name POINTER, the hook's pattern for "it" and "them" in a follow-up message, not a section.
MECHANISM = {("hooks/jev-ledger.py", 'ROUTED = re.compile(r"^(READ FULL|EXTRACT)\\s*\\| [^|]*?\\| (.+?) \\| \\d+ tok", re.M)'): 1,
             ("scripts/firing_report.py", '"""Section ids in a ledger row: refs is a list of "path#heading"; a routed ref ends in " (READ FULL)" or " (EXTRACT)"."""'): 1,
             ("scripts/firing_report.py", 'if ref.endswith(" (EXTRACT)"):'): 1,
             ("hooks/jev_terms.py", 'POINTER = re.compile(r"\\b(?:it|them)\\b", re.I)'): 1,
             ("hooks/jev_terms.py", 'return "ask" if JEV.search(p) or JEV_ID.search(p) or POINTER.search(p) else "ok"'): 1}
# The README and its two figures are updated in a separate change.
LATER = {"README.md", "images/how-it-works.svg", "images/how-it-works-dark.svg"}
PATTERN = r"\bEXTRACT\b|(?i:pointer)"


def scan_skill_text(code):
    """Lines under `code` (outside tests/ and the library copies) that name EXTRACT or a pointer, except the exact
    mechanism lines; also reports a mechanism line whose count in its file differs from the pinned one."""
    bad, seen = [], {}
    for root, dirs, files in os.walk(code):
        dirs[:] = [d for d in dirs if d not in ("tests", "docs", "cookbooks", "__pycache__", ".git")]
        for f in files:
            full = os.path.join(root, f)
            rel = os.path.relpath(full, code)
            if rel in LATER or not f.endswith((".py", ".md", ".sh", ".json", ".txt", ".svg")):
                continue
            for n, line in enumerate(open(full, encoding="utf-8"), 1):
                if not re.search(PATTERN, line):
                    continue
                if (rel, line.strip()) in MECHANISM:
                    seen[(rel, line.strip())] = seen.get((rel, line.strip()), 0) + 1
                else:
                    bad.append(f"{rel}:{n}: {line.strip()[:100]}")
    for key, want in MECHANISM.items():
        if seen.get(key, 0) != want:
            bad.append(f"{key[0]}: allowed line found {seen.get(key, 0)} times, pinned at {want}: {key[1][:60]}")
    return bad


def test_skill_text_matches_full_reads():
    """No file under jev-sources/ outside tests/ tells the reader a section arrives as a pointer, or names EXTRACT as
    something it will see (the README and its figures are updated separately; the library copies are data)."""
    bad = scan_skill_text(CODE)
    assert not bad, "\n".join(bad)


def test_skill_text_scan_reports_a_new_extract_line_beside_an_allowed_one(tmp_path):
    """A reader-facing line that merely contains an allowed fragment ("EXTRACT only:") is reported."""
    import shutil
    copy = tmp_path / "jev-sources"
    shutil.copytree(CODE, copy, ignore=shutil.ignore_patterns("tests", "docs", "cookbooks", "__pycache__", ".git"))
    assert scan_skill_text(str(copy)) == []
    with open(copy / "scripts" / "jev.py", "a") as f:
        f.write('\nprint("Large sections arrive as EXTRACT only: read them with --extract")\n')
    bad = scan_skill_text(str(copy))
    assert any("Large sections arrive as EXTRACT only" in b for b in bad), bad


def test_skill_text_says_every_listed_section_is_read_in_full():
    """SKILL.md says in plain words that every listed section is read in full."""
    text = " ".join(open(os.path.join(CODE, "SKILL.md"), encoding="utf-8").read().split())
    assert re.search(r"every listed section is read in full", text), "SKILL.md must say every listed section is read in full"
