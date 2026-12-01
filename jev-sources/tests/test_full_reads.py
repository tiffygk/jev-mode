"""Every section route.py lists reads in full: a section matched by meaning only, or a large keyword pick, prints
READ FULL like the rest, and no section is a pointer (EXTRACT). The keyword-or-meaning `by` field and the limiting-word
rule are unchanged; the depth no longer depends on them. The cases here use invented libraries, so they run anywhere."""
import json, os, re, sys

CODE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(CODE, "scripts")
REPO = os.path.dirname(CODE)


def _fresh(monkeypatch, data, semantic_off=True):
    """route and jev imported against `data`."""
    monkeypatch.setenv("JEV_SOURCES_DATA", str(data))
    monkeypatch.delenv("JEV_SOURCES_SETUP", raising=False)
    if semantic_off:
        monkeypatch.setenv("JEV_SEMANTIC", "off")
    else:
        monkeypatch.delenv("JEV_SEMANTIC", raising=False)
    sys.path.insert(0, SCRIPTS)
    for m in ("route", "jev", "read", "paths", "semantic", "applicability", "usage_log", "setups"):
        sys.modules.pop(m, None)
    import route, jev
    return route, jev


def _invented(tmp_path, pages, tokens=None):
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
                             line_end=heads[n + 1] if n + 1 < len(heads) else len(lines), kind="reference",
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
    assert set(b["read_ids"]) == {"docs/big#0", "docs/small#0"} and b["extract"] == []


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
    assert b["extract"] == [] and len(b["read_ids"]) == 6
    assert len(J.bundle([Q], log=False, cap=12000)["read_ids"]) == 4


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


# Lines that name EXTRACT for code that still handles a pointer section (an explicit depth, an old ledger row), not for
# the reader: jev.py prints them only when a section arrives at a lesser depth, which route.py no longer sends.
MECHANISM = (("scripts/jev.py", "EXTRACT (claims from it are unverified until read in full)"),
             ("scripts/jev.py", "EXTRACT only:"),
             ("hooks/jev-ledger.py", "ROUTED = re.compile"),
             ("scripts/firing_report.py", "(EXTRACT)"))
# The README and its two figure SVGs change later with the README, after the owner's sign-off on its wording.
LATER = {"README.md", "images/how-it-works.svg", "images/how-it-works-dark.svg"}


def test_skill_text_matches_full_reads():
    """No file under jev-sources/ outside tests/ tells the reader a section arrives as a pointer, or names EXTRACT as
    something it will see (the README and its figures wait for the README's sign-off; the library copies are data)."""
    bad = []
    for root, dirs, files in os.walk(CODE):
        dirs[:] = [d for d in dirs if d not in ("tests", "docs", "cookbooks", "__pycache__", ".git")]
        for f in files:
            full = os.path.join(root, f)
            rel = os.path.relpath(full, CODE)
            if rel in LATER or not f.endswith((".py", ".md", ".sh", ".json", ".txt", ".svg")):
                continue
            for n, line in enumerate(open(full, encoding="utf-8"), 1):
                if re.search(r"\bEXTRACT\b|(?i:pointer)", line) and not any(rel == p and s in line for p, s in MECHANISM):
                    bad.append(f"{rel}:{n}: {line.strip()[:100]}")
    assert not bad, "\n".join(bad)
