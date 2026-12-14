"""The setup switch for the v3 parts: JEV_SOURCES_SETUP names the switches a run turns on, joined by +
(wide+rerank turns on both). Unset or empty runs today's routing. This file is the only reader of the variable.
KNOWN holds only the parts this branch builds; any other name (a typo, a December trial name, a part never built)
stops the run with that name, so it can't run today's routing unnoticed.
No name starts with "jev": December's runner treats setups named jev* apart."""
import os, sys

KNOWN = ("wide",
         "rerank",
         "rerank-narrow",
         "free-trim")

# the switches that call Jev while a question is looked up; wide (route.limits) and the free trim ask Jev nothing
JEV = ("rerank", "rerank-narrow")


def active():
    """The switch names turned on, as a frozenset; empty when the variable is unset."""
    raw = os.environ.get("JEV_SOURCES_SETUP", "")
    names = frozenset(n.strip() for n in raw.split("+") if n.strip())
    unknown = sorted(names - set(KNOWN))
    if unknown:
        sys.exit(f"JEV_SOURCES_SETUP names an unknown setup: {', '.join(unknown)} (known: {', '.join(KNOWN)})")
    return names


def on(name: str) -> bool:
    return name in active()


def jev_on() -> bool:
    """True when any switch that calls Jev at lookup time is on."""
    return bool(active() & set(JEV))
