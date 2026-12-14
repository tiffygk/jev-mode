"""Where the code and the downloaded pages live. Code sits beside this file; pages live in
$JEV_SOURCES_DATA (default ~/.claude/jev-sources-data), never inside the repo."""
import os, shlex

CODE = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
DATA = os.path.expanduser(os.environ.get("JEV_SOURCES_DATA") or "~/.claude/jev-sources-data")
SCRIPTS = os.path.join(CODE, "scripts")
REFRESH = f"JEV_LIBRARY_TESTS=off bash {shlex.quote(os.path.join(CODE, 'refresh.sh'))} --fetch"  # a model runs this: the library tests would outlast its command limit


def private_dirs(path):
    """Make path and every missing folder above it owner-only: the client's own code (jev_client._private_dirs), so
    jev.py's folders and the client's log folder are made one way. Imported here, not at the top: jev_client imports
    usage_log, which imports this module."""
    import jev_client
    jev_client._private_dirs(path)
