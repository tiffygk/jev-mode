"""Where the tests that need the dated library copy find it: the folder JEV_SOURCES_TEST_LIBRARY names, and nowhere
else. With the variable unset or naming a missing folder, those tests skip, and the skip reason names the variable."""
import os
import pytest

VARIABLE = "JEV_SOURCES_TEST_LIBRARY"
TRIAL = os.path.expanduser(os.environ.get(VARIABLE) or "")
needs_trial = pytest.mark.skipif(
    not os.path.exists(os.path.join(TRIAL, "sections.jsonl")),
    reason=f"no dated library copy ({TRIAL or VARIABLE + ' is unset'}); set {VARIABLE} to its folder")


# --- the library the topic map was built from --------------------------------------------------------------
# topics.json records `_built_from`, the sha256 of the sections.jsonl it was built from. The tests that compare the map
# with a library's pages run against the library with that hash: the dated copy, else the library JEV_SOURCES_DATA
# names. After a refresh adds a page and the map is rebuilt, that is the refreshed library, not the dated copy.
import hashlib
import json

CODE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _sha(lib):
    try:
        return hashlib.sha256(open(os.path.join(lib, "sections.jsonl"), "rb").read()).hexdigest()
    except OSError:
        return None


def map_library(topics_path=None):
    """The library folder whose sections.jsonl hash is topics.json's `_built_from`, or None."""
    topics_path = topics_path or os.path.join(CODE, "topics.json")
    built = json.load(open(topics_path, encoding="utf-8")).get("_built_from")
    for lib in (TRIAL, os.path.expanduser(os.environ.get("JEV_SOURCES_DATA") or "")):
        if lib and built and _sha(lib) == built:
            return lib
    return None


MAP_LIB = map_library()
needs_map_library = pytest.mark.skipif(
    MAP_LIB is None,
    reason=f"no library matches topics.json's _built_from; set {VARIABLE} to the dated copy or JEV_SOURCES_DATA to the "
           "library the map was built from, or run scripts/build_topic_map.py")
