"""jev.py --stdin: the question arrives on standard input through a quoted heredoc, so the shell never parses it."""
import io, json, os, subprocess, sys
import pytest

CODE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(CODE, "scripts")
sys.path.insert(0, SCRIPTS)


@pytest.fixture
def J(monkeypatch, tmp_path):
    import jev
    seen = []

    def route(q, model=None):
        seen.append(q)
        return dict(definitions=[], semantic="on", sections=[dict(
            id="a", path="a.md", heading="Ha", kind="reference", tokens=10, depth="READ FULL", by="keyword",
            needs=None, status=None, note=None)])
    monkeypatch.setattr(jev.R, "route", route)
    monkeypatch.setattr(jev.RD, "render", lambda sid, extract_terms=None: f"CITE AS: {sid}\nbody of {sid}")
    monkeypatch.setattr(jev.paths, "DATA", str(tmp_path / "plandata"))
    monkeypatch.setenv("JEV_LOG", "off")
    jev.seen = seen
    return jev


def run(J, monkeypatch, capsys, argv, stdin=None):
    monkeypatch.setattr(sys, "argv", ["jev.py"] + argv)
    if stdin is not None:
        monkeypatch.setattr(sys, "stdin", io.StringIO(stdin))
    code = J.main()
    out = capsys.readouterr()
    return code, out.out, out.err


def test_stdin_matches_positional(J, monkeypatch, capsys):
    c1, pos, _ = run(J, monkeypatch, capsys, ["q one", "--docs-words", "docs q", "--also", "q two", "--also", "q three"])
    routed_pos = list(J.seen)
    J.seen.clear()
    c2, std, _ = run(J, monkeypatch, capsys, ["--stdin"],
                     "question: q one\ndocs-words: docs q\nalso: q two\nalso: q three\n")
    assert c1 == c2 == 0
    assert std == pos
    assert J.seen == routed_pos == ["q one", "docs q", "q two", "q three"]


def test_stdin_question_with_shell_characters_is_data(tmp_path):
    nasty = "can I use \"x\" and 'y' and `z` and $(touch x); rm -rf q?  "
    work = tmp_path / "work"
    work.mkdir()
    hook = tmp_path / "hook"
    hook.mkdir()
    # jev.py itself runs; only the router is replaced, so the test needs no library and records what reached it
    (hook / "sitecustomize.py").write_text(
        "import sys\n"
        f"sys.path.insert(0, {SCRIPTS!r})\n"
        "import route\n"
        "def fake(q, model=None):\n"
        f"    open({str(tmp_path / 'routed.txt')!r}, 'w', encoding='utf-8').write(q)\n"
        "    return dict(definitions=[], semantic='on', sections=[])\n"
        "route.route = fake\n", encoding="utf-8")
    script = f"cd {work} && python3 {os.path.join(SCRIPTS, 'jev.py')} --stdin <<'Q'\nquestion: {nasty}\nQ\n"
    env = dict(os.environ, JEV_SOURCES_DATA=str(tmp_path / "d"), JEV_LOG="off", JEV_CHECK="off", PYTHONPATH=str(hook))
    r = subprocess.run(["/bin/sh", "-c", script], capture_output=True, text=True, env=env)
    assert r.returncode == 0, r.stderr
    assert open(tmp_path / "routed.txt", encoding="utf-8").read() == nasty
    assert not (work / "x").exists()


@pytest.mark.parametrize("extra", [["a positional"], ["--docs-words", "w"], ["--also", "w"]])
def test_stdin_and_positional_together_exit_2(J, monkeypatch, capsys, extra):
    code, _, err = run(J, monkeypatch, capsys, ["--stdin"] + extra, "question: q\n")
    assert code == 2 and "--stdin" in err


def test_stdin_empty_exits_2(J, monkeypatch, capsys):
    code, _, err = run(J, monkeypatch, capsys, ["--stdin"], "")
    assert code == 2 and "question" in err


def test_stdin_line_with_no_known_prefix_exits_2_naming_it(J, monkeypatch, capsys):
    code, _, err = run(J, monkeypatch, capsys, ["--stdin"], "question: q\nbogus line here\n")
    assert code == 2 and "bogus line here" in err


def test_reminder_and_skill_name_the_heredoc():
    sys.path.insert(0, os.path.join(CODE, "hooks"))
    import jev_terms
    skill = open(os.path.join(CODE, "SKILL.md"), encoding="utf-8").read()
    reminder = open(os.path.join(CODE, "hooks", "jev-prompt-reminder.py"), encoding="utf-8").read()
    for text in (skill, reminder, jev_terms.BRIEF):
        assert "jev.py --stdin <<'Q'" in text
