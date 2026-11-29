"""-h and --help print usage and exit 0; they are never routed, looked up or logged as a question or section id."""
import os, subprocess, sys
import pytest

CODE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(CODE, "scripts")
REAL = os.path.expanduser(os.environ.get("JEV_SOURCES_DATA") or "~/.claude/jev-sources-data")
EARLIER = '{"ts": "2026-11-01T00:00:00Z", "question": "an earlier real question"}\n'


@pytest.fixture
def library(tmp_path):
    """A copy of the index plus links to the real page folders, with one earlier line in each log; nothing is written
    to the real library."""
    if not os.path.exists(os.path.join(REAL, "sections.jsonl")):
        pytest.skip("no library on this machine")
    lib = tmp_path / "lib"
    lib.mkdir()
    (lib / "sections.jsonl").write_text(open(os.path.join(REAL, "sections.jsonl"), encoding="utf-8").read(), encoding="utf-8")
    for name in ("docs", "cookbooks", "patterns", "blog"):
        if os.path.isdir(os.path.join(REAL, name)):
            os.symlink(os.path.join(REAL, name), lib / name)
    (lib / "logs").mkdir()
    for name in ("route", "read"):
        (lib / "logs" / f"{name}.jsonl").write_text(EARLIER, encoding="utf-8")
    return lib


def run(lib, script, flag):
    env = {**{k: v for k, v in os.environ.items() if k != "JEV_LOG"}, "JEV_SOURCES_DATA": str(lib), "JEV_SEMANTIC": "off"}
    return subprocess.run([sys.executable, os.path.join(SCRIPTS, script), flag], capture_output=True, text=True, env=env)


@pytest.mark.parametrize("flag", ["-h", "--help"])
def test_help_prints_usage_and_logs_nothing(library, flag):
    r = run(library, "route.py", flag)
    assert r.returncode == 0, (r.returncode, r.stdout, r.stderr)
    assert r.stdout.startswith("usage: route.py"), r.stdout
    assert (library / "logs" / "route.jsonl").read_text(encoding="utf-8") == EARLIER


@pytest.mark.parametrize("flag", ["-h", "--help"])
def test_read_help_prints_usage_and_logs_nothing(library, flag):
    r = run(library, "read.py", flag)
    assert r.returncode == 0, (r.returncode, r.stdout, r.stderr)
    assert r.stdout.startswith("usage: read.py"), r.stdout
    assert (library / "logs" / "read.jsonl").read_text(encoding="utf-8") == EARLIER


def test_bare_h_inside_an_unquoted_question_is_routed(library):
    env = {**{k: v for k, v in os.environ.items() if k != "JEV_LOG"}, "JEV_SOURCES_DATA": str(library), "JEV_SEMANTIC": "off"}
    r = subprocess.run([sys.executable, os.path.join(SCRIPTS, "route.py"), "what", "does", "-h", "mean"],
                       capture_output=True, text=True, env=env)
    assert r.returncode == 0, (r.returncode, r.stdout, r.stderr)
    assert "usage:" not in r.stdout, r.stdout
    lines = (library / "logs" / "route.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2 and '"question": "what does -h mean"' in lines[1], lines


@pytest.mark.parametrize("argv", [["--json", "--help"], ["--model", "jev-1.13.0", "-h"]])
def test_help_after_other_flags_prints_usage_and_logs_nothing(library, argv):
    env = {**{k: v for k, v in os.environ.items() if k != "JEV_LOG"}, "JEV_SOURCES_DATA": str(library), "JEV_SEMANTIC": "off"}
    r = subprocess.run([sys.executable, os.path.join(SCRIPTS, "route.py"), *argv], capture_output=True, text=True, env=env)
    assert r.returncode == 0, (r.returncode, r.stdout, r.stderr)
    assert r.stdout.startswith("usage: route.py"), r.stdout
    assert (library / "logs" / "route.jsonl").read_text(encoding="utf-8") == EARLIER
