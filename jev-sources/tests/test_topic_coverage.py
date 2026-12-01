"""The topic map names every page of the library. test_live_library_pages_are_all_in_the_topic_map reads the live
library (library_tests.FILES lists this file, so a refresh runs it); the rest use copies and run anywhere there is a
dated library copy (JEV_SOURCES_TEST_LIBRARY, else the default path in dated_library.py)."""
import json, os, shutil, subprocess, sys
import pytest
from dated_library import TRIAL, VARIABLE, needs_trial

CODE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(CODE, "scripts")
REBUILD = "run scripts/build_topic_map.py"
NEW_PAGE = "docs/invented__added_page.md"


def builder():
    sys.path.insert(0, SCRIPTS)
    sys.modules.pop("build_topic_map", None)
    import build_topic_map
    return build_topic_map


def library_copy(tmp_path):
    """The dated library copy's index and page folders, plus one page it did not have."""
    lib = tmp_path / "lib"
    lib.mkdir()
    shutil.copy(os.path.join(TRIAL, "sections.jsonl"), lib / "sections.jsonl")
    for d in ("docs", "cookbooks", "patterns", "blog"):
        if os.path.isdir(os.path.join(TRIAL, d)):
            shutil.copytree(os.path.join(TRIAL, d), lib / d)
    body = "# Invented added page\n\nThe zebrafish quokka protocol holds three zebrafish quokka frames, and a zebrafish quokka frame holds slots.\n"
    (lib / NEW_PAGE).write_text(body, encoding="utf-8")
    row = {"id": "docs/invented__added_page#0", "path": NEW_PAGE, "heading": "Invented added page", "kind": "reference",
           "level": 1, "tokens": 30, "line_start": 1, "line_end": 3}
    with open(lib / "sections.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(row) + "\n")
    return lib


@pytest.mark.skipif(not os.path.exists(os.path.join(builder().DATA, "sections.jsonl")), reason="no live library on this machine")
def test_live_library_pages_are_all_in_the_topic_map():
    """Every page of the live library has an entry in topics.json. A refresh that adds a page fails this until the map
    is rebuilt."""
    b = builder()
    problems = b.coverage_problems(b.DATA)
    assert not problems, "\n".join(problems)


def hand_kept():
    """The hand-kept entries of topics.json, the part build_topic_map.py keeps on a rebuild."""
    full = json.load(open(os.path.join(CODE, "topics.json"), encoding="utf-8"))["topics"]
    return {"topics": [t for t in full if "(page:" not in t["name"]]}


@needs_trial
def test_a_page_added_to_the_library_is_named_as_uncovered(tmp_path):
    """A map built from the dated copy covers it; the same library with one more page leaves that page uncovered."""
    b = builder()
    mine = tmp_path / "topics.json"
    mine.write_text(json.dumps(b.build(TRIAL, hand_kept())), encoding="utf-8")
    assert b.coverage_problems(TRIAL, str(mine)) == []
    problems = b.coverage_problems(str(library_copy(tmp_path)), str(mine))
    assert len(problems) == 1 and NEW_PAGE in problems[0] and REBUILD in problems[0], problems


MAP_TESTS = ["tests/test_map_full.py::test_full_map_is_the_builders_output",
             "tests/test_map_full.py::test_every_page_reachable",
             "tests/test_map_full.py::test_each_new_entry_routes_to_its_page_by_keyword",
             "tests/test_map_full.py::test_new_entries_need_word_start"]


def pytest_in(code, env, *tests):
    return subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--color=no", "-rs", *tests],
                          cwd=code, env=env, capture_output=True, text=True)


def code_copy(tmp_path):
    code = tmp_path / "jev-sources"
    shutil.copytree(CODE, code, ignore=shutil.ignore_patterns("docs", "cookbooks", "__pycache__", ".git"))
    return code


@needs_trial
def test_refresh_flow_replayed_with_the_test_library_unset(tmp_path):
    """A refresh adds a page: the coverage test fails naming it; build_topic_map.py rebuilds the map from the refreshed
    library (JEV_SOURCES_DATA); the map-consistency tests then pass against that library, with JEV_SOURCES_TEST_LIBRARY
    unset so the dated copy is the default. Runs in a temp copy of the code; the worktree's topics.json is not touched."""
    lib = library_copy(tmp_path)
    code = code_copy(tmp_path)
    env = {k: v for k, v in os.environ.items() if k != VARIABLE}
    env.update({"JEV_SOURCES_DATA": str(lib), "JEV_SEMANTIC": "off", "JEV_LOG": "off", "JEV_CHECK": "off", "JEV_LIBRARY_TESTS": "off"})
    before = pytest_in(code, env, "tests/test_topic_coverage.py::test_live_library_pages_are_all_in_the_topic_map")
    assert before.returncode != 0 and NEW_PAGE in before.stdout and REBUILD in before.stdout, before.stdout[-1500:]
    built = subprocess.run([sys.executable, str(code / "scripts" / "build_topic_map.py")], cwd=code, env=env, capture_output=True, text=True)
    assert built.returncode == 0, built.stderr
    assert NEW_PAGE in open(code / "topics.json", encoding="utf-8").read()
    after = pytest_in(code, env, "tests/test_topic_coverage.py::test_live_library_pages_are_all_in_the_topic_map", *MAP_TESTS)
    assert after.returncode == 0 and "skipped" not in after.stdout and "5 passed" in after.stdout, after.stdout[-1500:]


@needs_trial
def test_a_map_built_from_no_library_skips_the_map_tests_with_a_reason(tmp_path):
    """topics.json whose _built_from matches no library: the map-consistency tests skip, and the reason names the
    variables and the rebuild command."""
    code = code_copy(tmp_path)
    full = json.load(open(code / "topics.json", encoding="utf-8"))
    full["_built_from"] = "0" * 64
    (code / "topics.json").write_text(json.dumps(full), encoding="utf-8")
    env = {**os.environ, "JEV_SEMANTIC": "off", "JEV_LOG": "off", "JEV_CHECK": "off", "JEV_LIBRARY_TESTS": "off"}
    ran = pytest_in(code, env, *MAP_TESTS)
    assert ran.returncode == 0 and "4 skipped" in ran.stdout, ran.stdout[-1500:]
    for want in (VARIABLE, "JEV_SOURCES_DATA", "run scripts/build_topic_map.py"):
        assert want in ran.stdout, want


def test_the_library_tests_run_this_file():
    sys.path.insert(0, SCRIPTS)
    sys.modules.pop("library_tests", None)
    import library_tests
    assert "test_topic_coverage.py" in library_tests.FILES
