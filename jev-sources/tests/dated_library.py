"""Where the tests that need the dated library copy find it: the folder JEV_SOURCES_TEST_LIBRARY names, else the
default below. A missing folder skips those tests, and the skip reason names the variable."""
import os
import pytest

VARIABLE = "JEV_SOURCES_TEST_LIBRARY"
TRIAL = os.path.expanduser(os.environ.get(VARIABLE) or "~/.claude/jev-sources-trials/library-2026-11-29")
needs_trial = pytest.mark.skipif(
    not os.path.exists(os.path.join(TRIAL, "sections.jsonl")),
    reason=f"no dated library copy at {TRIAL}; set {VARIABLE} to its folder")
