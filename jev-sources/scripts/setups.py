"""The setup switch for eval trials: JEV_SOURCES_SETUP names the trial setups a run turns on, joined by +
(picks-12+cap-24k turns on both). Unset or empty runs today's routing. This file is the only reader of the variable.
A name outside KNOWN stops the run with that name, so a typo can't run today's routing unnoticed."""
import os, sys

KNOWN = ("today",)


def active():
    """The setup names turned on, as a frozenset; empty when the variable is unset."""
    raw = os.environ.get("JEV_SOURCES_SETUP", "")
    names = frozenset(n.strip() for n in raw.split("+") if n.strip())
    unknown = sorted(names - set(KNOWN))
    if unknown:
        sys.exit(f"JEV_SOURCES_SETUP names an unknown setup: {', '.join(unknown)} (known: {', '.join(KNOWN)})")
    return names


def on(name):
    return name in active()
