"""The complete topic map: topics.json holds today's 37 entries (tests/topics_today.json, as of 9f5140d) first, then one
entry per other library page, built by scripts/build_topic_map.py from the library's own titles, headings and
distinctive terms. route.py reads it with no switch."""
import json, os, re, sys
import pytest

CODE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(CODE, "scripts")
from dated_library import TRIAL, needs_trial, MAP_LIB, needs_map_library  # the dated library copy: JEV_SOURCES_TEST_LIBRARY
# the eval's study questions live outside the repo; the firing check runs when this names them
STUDY = os.environ.get("JEV_STUDY_QUESTIONS", "")
needs_study = pytest.mark.skipif(not os.path.exists(STUDY), reason="JEV_STUDY_QUESTIONS names no study-questions file")
FIRE_BAR = 0.15  # an entry firing on more than this share of study questions pulls sections into unrelated ones
TODAY = json.load(open(os.path.join(CODE, "tests", "topics_today.json"), encoding="utf-8"))["topics"]
FULL = os.path.join(CODE, "topics.json")


@pytest.fixture
def builder():
    sys.path.insert(0, SCRIPTS)
    sys.modules.pop("build_topic_map", None)
    import build_topic_map
    yield build_topic_map
    sys.modules.pop("build_topic_map", None)


def fresh_route(monkeypatch, data):
    """route imported against the library `data`: paths reads JEV_SOURCES_DATA at import, so drop the modules that hold it."""
    monkeypatch.setenv("JEV_SOURCES_DATA", data)
    monkeypatch.setenv("JEV_SEMANTIC", "off")
    sys.path.insert(0, SCRIPTS)
    for m in ("route", "jev", "read", "paths", "semantic", "applicability", "usage_log"):
        sys.modules.pop(m, None)
    import route
    return route


@pytest.fixture
def mods(monkeypatch):
    import numpy, model2vec  # noqa: F401  meaning matching must be on
    monkeypatch.setenv("JEV_SOURCES_DATA", TRIAL)
    monkeypatch.delenv("JEV_SEMANTIC", raising=False)
    sys.path.insert(0, SCRIPTS)
    import route, jev
    return route, jev


def fires(t, by_name, q):
    """The test route.py applies to a topic: its regex (or the one match_of names), searched after a word boundary."""
    m = t.get("match") or by_name[t["match_of"]]["match"]
    return bool(re.search(r"\b(?:" + m + ")", q, re.I))


def new_entries():
    return json.load(open(FULL, encoding="utf-8"))["topics"][len(TODAY):]


def lib_pages(lib=None):
    lib = lib or MAP_LIB
    return list(dict.fromkeys(json.loads(l)["path"] for l in open(os.path.join(lib, "sections.jsonl"), encoding="utf-8")))


# --- the full map ---------------------------------------------------------------------------------------------

def test_full_map_keeps_today_entries():
    full = json.load(open(FULL, encoding="utf-8"))["topics"]
    assert full[:len(TODAY)] == TODAY
    assert len(full) > len(TODAY)  # topics.json is the full map, not only today's entries
    names = [t["name"] for t in full]
    assert len(names) == len(set(names))


@needs_map_library
def test_full_map_is_the_builders_output(builder):
    """topics.json is what the script writes from the library it was built from: nothing in it is hand-tuned."""
    assert builder.build(MAP_LIB, {"topics": TODAY}) == json.load(open(FULL, encoding="utf-8"))


@needs_map_library
def test_every_page_reachable():
    """Every page in sections.jsonl is named by some entry, and each new entry names one page today's map leaves out."""
    full = json.load(open(FULL, encoding="utf-8"))["topics"]
    named = {p.split("#")[0] for t in full for p in t["paths"]}
    assert set(lib_pages()) <= named, sorted(set(lib_pages()) - named)
    today = {p.split("#")[0] for t in TODAY for p in t["paths"]}
    new = [t["paths"] for t in new_entries()]
    assert all(len(p) == 1 and p[0] not in today for p in new)
    assert sorted(p[0] for p in new) == sorted(set(lib_pages()) - today)


# Pages the map reaches only through meaning matching: with meaning matching off their entry fires but its section is cut,
# because earlier topic entries fill the 10-section list. Routing is not changed for them; the test fails if any other
# page joins this list, or if one of these starts routing by keyword.
KNOWN_MEANING_ONLY = {"blog/jack-jill-jev-case-study.txt"}  # four earlier topic entries (the launch post's `top: 5` among them) fill the list


@needs_map_library
def test_each_new_entry_routes_to_its_page_by_keyword(monkeypatch, builder):
    """With meaning matching off, routing the entry's own probe (its page's title words plus its first term) fires the
    entry and returns a section of its page picked by keyword or topic (by == "keyword"): the page is reachable through
    route.py's topic step, not only listed and not only by meaning."""
    route = fresh_route(monkeypatch, MAP_LIB)
    probes = builder.probes(MAP_LIB, {"topics": TODAY})
    missed = []
    for t in new_entries():
        res = route.route(probes[t["paths"][0]])
        if t["name"] not in res["topics"] or not any(s["path"] == t["paths"][0] and s["by"] == "keyword" for s in res["sections"]):
            missed.append(t["paths"][0])
    assert set(missed) == KNOWN_MEANING_ONLY, sorted(set(missed) ^ KNOWN_MEANING_ONLY)


@needs_map_library
@needs_study
def test_no_entry_fires_on_too_many_study_questions(builder):
    """Each new entry's share of the questions it could fire on: all of them, or for an entry gated on a language, the
    questions that name that language (a share of all questions hides a gated entry firing on most of its own)."""
    full = json.load(open(FULL, encoding="utf-8"))["topics"]
    by_name = {t["name"]: t for t in full}
    qs = study_questions()
    wide = {}
    for t in new_entries():
        lang = builder.lang_of(t["paths"][0])
        pool = [q for q in qs if re.search(r"\b(?:" + lang + r")\b", q, re.I)] if lang else qs
        wide[t["name"]] = round(sum(fires(t, by_name, q) for q in pool) / len(pool), 3)
    assert {n: s for n, s in wide.items() if s > FIRE_BAR} == {}


def study_questions():
    out = []
    for l in open(STUDY, encoding="utf-8"):
        r = json.loads(l)
        out += [r["question"]] + list(r.get("also") or [])
    return out


@needs_trial
def test_trace_leaves_output_unchanged(mods, builder):
    """With the full map, trace on and off print the same, and every label is one the trace already uses."""
    route, jev = mods
    legal = next(t for t in new_entries() if t["paths"] == ["docs/legal.md"])  # a new entry is in the map route.py reads
    assert legal["name"] in route.route(builder.probes(TRIAL, {"topics": TODAY})["docs/legal.md"])["topics"]
    labels = {"picked", "topic_limit", "topic_fill", "keyword_page_cap", "keyword_cut", "no_keyword_score"}
    for q in ("How do I handle a RateLimitError in the JavaScript SDK?",
              "Can I use Jev as a tool-call safety gate in LangChain?",
              "Is there a cap on how many questions I can put in one call?"):
        plain, traced = route.route(q), route.route(q, trace=True)
        assert json.dumps(plain) == json.dumps({k: v for k, v in traced.items() if k != "trace"}), q
        assert {e["kw_loss"] for e in traced["trace"]} <= labels
        bp, bt = jev.bundle([q], log=False), jev.bundle([q], log=False, trace=True)
        assert json.dumps(bp) == json.dumps({k: v for k, v in bt.items() if k != "trace"}), q


# --- the builder, on an invented library ----------------------------------------------------------------------

def invented(tmp_path, pages):
    """pages: path -> markdown; one section per heading line."""
    rows = []
    for path, body in pages.items():
        f = tmp_path / path
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(body)
        lines = body.split("\n")
        heads = [(i, l) for i, l in enumerate(lines) if l.startswith("#")]
        for k, (i, l) in enumerate(heads):
            end = heads[k + 1][0] if k + 1 < len(heads) else len(lines)
            rows.append({"id": f"{path[:-3]}#{k}", "path": path, "heading": l.lstrip("# ").strip(),
                         "level": len(l) - len(l.lstrip("#")), "line_start": i + 1, "line_end": end,
                         "kind": "sdk" if "sdk__" in path else "reference", "tokens": 10})
    (tmp_path / "sections.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    return str(tmp_path)


FILLER = "# Notes {n}\n\nshared words appear on every page here.\n"


def test_builder_entry_per_uncovered_page(tmp_path, builder):
    lib = invented(tmp_path, {
        "docs/covered.md": "# Covered\n\nalready mapped today.\n",
        "docs/gizmo.md": "# Gizmo flanges\n\n## Sprocket tension\n\nshared words, and a sprocket.\n",
        **{f"docs/f{n}.md": FILLER.format(n=n) for n in range(5)},
    })
    today = {"topics": [{"name": "covered", "match": "covered", "paths": ["docs/covered.md"]}]}
    out = builder.build(lib, today)
    assert out["topics"][0] == today["topics"][0]
    gizmo = [t for t in out["topics"] if t["paths"] == ["docs/gizmo.md"]]
    assert len(gizmo) == 1 and not [t for t in out["topics"] if t["paths"] == ["docs/covered.md"]][1:]
    by_name = {t["name"]: t for t in out["topics"]}
    assert fires(gizmo[0], by_name, "how do I set sprocket tension?")
    assert fires(gizmo[0], by_name, "what are gizmo flanges")
    assert not fires(gizmo[0], by_name, "which shared words appear?")  # words on many pages are not its terms


def test_builder_gates_sdk_pages_by_language(tmp_path, builder):
    lib = invented(tmp_path, {
        "docs/sdk__python__api__exceptions.md": "# Exceptions\n\n## TypeSafeTimeoutError\n\nraised on timeout.\n",
        **{f"docs/f{n}.md": FILLER.format(n=n) for n in range(5)},
    })
    out = builder.build(lib, {"topics": []})
    t = next(t for t in out["topics"] if t["paths"] == ["docs/sdk__python__api__exceptions.md"])
    assert fires(t, {}, "Which exceptions does the Python SDK raise?")
    assert not fires(t, {}, "Which exceptions does the JavaScript SDK raise?")
    assert not fires(t, {}, "What exceptions to the rule are there?")


def test_builder_drops_title_words_most_of_its_sdk_uses(tmp_path, builder):
    """A gated SDK page's title word that most pages of its language use names the SDK, not the page: the gate
    already asks for the language, so as a term it would fire on most of that language's questions."""
    widget = "client widget words here.\n"
    lib = invented(tmp_path, {
        "docs/sdk__python__api__clients__sync.md": "# Synchronous client\n\n## Calls\n\nthe synchronous client.\n",
        **{f"docs/sdk__python__api__p{n}.md": f"# Part {n}\n\n{widget}" for n in range(3)},
        **{f"docs/f{n}.md": FILLER.format(n=n) for n in range(5)},
    })
    out = builder.build(lib, {"topics": []})
    t = next(t for t in out["topics"] if t["paths"] == ["docs/sdk__python__api__clients__sync.md"])
    assert fires(t, {}, "How do I use the synchronous client in Python?")
    assert not fires(t, {}, "How do I build a client in Python?")


def test_rebuild_after_a_refresh_drops_stale_entries(tmp_path, builder, monkeypatch):
    """main() keeps only the hand-kept entries (no "(page:" in the name) and rebuilds the rest from the library, so a page
    renamed or deleted by a refresh does not keep its old entry."""
    hand = {"topics": [{"name": "covered", "match": "covered", "paths": ["docs/covered.md"]}]}
    filler = {f"docs/f{n}.md": FILLER.format(n=n) for n in range(5)}
    code, lib = tmp_path / "code", tmp_path / "lib"
    code.mkdir(), lib.mkdir()
    invented(lib, {"docs/covered.md": "# Covered\n\nalready mapped.\n",
                   "docs/gizmo.md": "# Gizmo flanges\n\n## Sprocket tension\n\nshared words, and a sprocket.\n",
                   "docs/old.md": "# Zork quibbles\n\n## Quibble gaskets\n\na zork and a quibble.\n", **filler})
    (code / "topics.json").write_text(json.dumps(builder.build(str(lib), hand)))
    invented(lib, {"docs/covered.md": "# Covered\n\nalready mapped.\n",
                   "docs/gizmo.md": "# Widget flanges\n\n## Sprocket tension\n\nshared words, and a sprocket.\n", **filler})
    (lib / "docs" / "old.md").unlink()
    monkeypatch.setattr(builder, "CODE", str(code))
    monkeypatch.setattr(builder, "DATA", str(lib))
    builder.main()
    names = [t["name"] for t in json.load(open(code / "topics.json"))["topics"]]
    assert "covered" in names
    assert "Widget flanges (page: docs/gizmo.md)" in names
    assert not [n for n in names if "Gizmo" in n or "old.md" in n], names


@needs_map_library
def test_new_entries_need_word_start(builder):
    """No generated entry fires on its own words glued after letters ("zqupdates"): the full map must not match inside a word."""
    probes = builder.probes(MAP_LIB, {"topics": TODAY})
    full = json.load(open(FULL, encoding="utf-8"))["topics"]
    by_name = {t["name"]: t for t in full}
    bad = []
    for t in new_entries():
        lang = builder.lang_of(t["paths"][0])
        skip = set(lang.split("|")) if lang else set()
        q = " ".join(("zq" + w if w.lower() not in skip else w) for w in probes[t["paths"][0]].split())
        if fires(t, by_name, q):
            bad.append((t["name"], q))
    assert bad == []


def test_map_note_names_no_switch():
    note = json.load(open(FULL, encoding="utf-8"))["_note"]
    assert "setup" not in note and "map-full" not in note


def test_fixture_note_names_no_file_outside_the_library():
    """tests/topics_today.json's _note describes the file without naming a .md file outside the library's own folders."""
    note = json.load(open(os.path.join(CODE, "tests", "topics_today.json"), encoding="utf-8"))["_note"]
    named = re.findall(r"[\w./ -]*\.md\b", note)
    outside = [n.strip() for n in named if not n.strip().startswith(("docs/", "cookbooks/", "patterns/", "blog/"))]
    assert not outside, outside
