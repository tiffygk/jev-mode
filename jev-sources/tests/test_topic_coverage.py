"""The topic map names every page of the library. test_live_library_pages_are_all_in_the_topic_map reads the live
library (library_tests.FILES lists this file, so a refresh runs it); the rest use copies and run anywhere there is a
dated library copy (JEV_SOURCES_TEST_LIBRARY, else the default path in dated_library.py)."""
import json, os, shutil, subprocess, sys
import pytest
from dated_library import TRIAL, needs_trial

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
           "tokens": 30, "line_start": 1, "line_end": 3}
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


@needs_trial
def test_a_page_added_to_the_library_is_named_as_uncovered(tmp_path):
    b = builder()
    assert b.coverage_problems(TRIAL) == []
    problems = b.coverage_problems(str(library_copy(tmp_path)))
    assert len(problems) == 1 and NEW_PAGE in problems[0] and REBUILD in problems[0], problems


@needs_trial
def test_rebuilding_on_a_copy_with_an_added_page_leaves_the_map_tests_green(tmp_path):
    """The script's own rebuild step, run on copies, turns the coverage problem into a pass and leaves the tests that
    pin the map to the dated copy passing when that copy is the rebuilt library."""
    lib = library_copy(tmp_path)
    code = tmp_path / "jev-sources"
    shutil.copytree(CODE, code, ignore=shutil.ignore_patterns("docs", "cookbooks", "__pycache__", ".git"))
    env = {**os.environ, "JEV_SOURCES_DATA": str(lib), "JEV_SOURCES_TEST_LIBRARY": str(lib), "JEV_SEMANTIC": "off",
           "JEV_LOG": "off", "JEV_CHECK": "off", "JEV_LIBRARY_TESTS": "off"}
    built = subprocess.run([sys.executable, str(code / "scripts" / "build_topic_map.py")], cwd=code, env=env, capture_output=True, text=True)
    assert built.returncode == 0, built.stderr
    assert NEW_PAGE in open(code / "topics.json", encoding="utf-8").read()
    ran = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--color=no",
                          "tests/test_map_full.py::test_full_map_is_the_builders_output",
                          "tests/test_map_full.py::test_every_page_reachable",
                          "tests/test_improved_together.py::test_route_docstring_states_the_counts_the_code_uses",
                          "tests/test_topic_coverage.py::test_live_library_pages_are_all_in_the_topic_map"],
                         cwd=code, env=env, capture_output=True, text=True)
    assert ran.returncode == 0, ran.stdout[-1500:]


def test_the_library_tests_run_this_file():
    sys.path.insert(0, SCRIPTS)
    sys.modules.pop("library_tests", None)
    import library_tests
    assert "test_topic_coverage.py" in library_tests.FILES
