"""When the reminder fires. decide() is used by the hook, the scoring script and the tests, so the rule that was
measured is the rule that runs. Candidate rules were fixed on 2026-10-14 before any labels existed."""
import re
from jev_terms import JEV, JEV_ID, HANDBACK, DESIGN, BUILD, topic_text, repo_chore

CONTINUATION = re.compile(r"^\s*This session is being continued from a previous conversation", re.I)
# Jev 1.14 terms today's JEV pattern misses ("Box" alone is a common word, so only the compound counts).
EXTRA = re.compile(r"\bbox (primitive|question)s?\b|\btypesafe-danger-zone[\w-]*", re.I)
# skip_mentions (step 4.8, tuned on the firing set's development half): skip_continuations, quiet on kinds of message
# that only mention Jev. A relayed status note from another session, opening the message:
_LEAD = r"^\s*(?:<pasted_content[^>]*>\s*)?"
NOTE = re.compile(_LEAD + r"(?:this is (?:also )?)?(?:an? )?(?:(?:status )?(?:notes?|updates?|messages?)|status) from "
                  r"(?:the |an? )?(?:[\w-]+ ){0,2}session\b|" + _LEAD + r"relay(?:ing|ed)? from (?:the |an? )?(?:[\w-]+ ){0,2}"
                  r"session\b|" + _LEAD + r"(?:parallel|other|another|peer) session(?:'s)? (?:status|notes?|updates?)\b", re.I)
# talk about the hooks themselves
HOOK_TALK = re.compile(r"\b(?:reminder|dispatch) hooks?\b", re.I)
# this skill's own name; it names the tool, not Jev, unless the message also asks how Jev works (a DESIGN word)
SOURCES_NAME = re.compile(r"\bjev(?:'s|\u2019s|s)?[ -]sources?\b", re.I)
RULES = ("current", "skip_continuations", "needs_design_word", "once_per_topic", "combined", "skip_mentions")
WINDOW = 10  # prompts in one session within which the same Jev words don't fire again
DEFAULT_RULE = "skip_mentions"  # kept in step 4.8 over skip_continuations on the firing set's development half


def jev_words(prompt, extra=True):
    t = topic_text(prompt)
    found = {m.group(0).lower() for m in JEV.finditer(t)}
    if extra:
        # header names are usually in backticks, which topic_text strips, so EXTRA also reads the raw prompt
        for s in (t, prompt):
            found |= {m.group(0).lower() for m in EXTRA.finditer(s)}
    return sorted(found)


def decide(prompt, rule="current", recent=frozenset()):
    """(fire, reason, words). recent: Jev words that fired in this session within the last WINDOW prompts."""
    if rule not in RULES:
        raise ValueError(f"unknown rule {rule!r}")
    if not isinstance(prompt, str) or HANDBACK.search(prompt):
        return False, "handback", []
    if rule == "skip_mentions":
        return _skip_mentions(prompt)
    words = jev_words(prompt, extra=(rule != "current"))  # "current" stays exactly today's hook
    if not words:
        return False, "no_jev_word", []
    if rule == "current":
        return True, "jev_word", words
    if CONTINUATION.search(prompt):
        return False, "continuation", words
    design = bool(DESIGN.search(topic_text(prompt)))
    if rule in ("needs_design_word", "combined") and not design:
        return False, "no_design_word", words
    if rule in ("once_per_topic", "combined") and set(words) <= set(recent):
        return False, "repeat", words
    return True, "jev_design" if design else "jev_word", words


def _skip_mentions(prompt):
    t = topic_text(prompt)
    words = sorted(set(jev_words(SOURCES_NAME.sub(" ", prompt))) | {m.group(0).lower() for m in JEV_ID.finditer(t)})
    if not words and SOURCES_NAME.search(t) and DESIGN.search(t):
        words = jev_words(prompt)  # the tool's name beside a question about how Jev works
    if not words:
        return False, "no_jev_word", []
    if CONTINUATION.search(prompt):
        return False, "continuation", words
    if NOTE.search(prompt):
        return False, "relayed_note", words
    if HOOK_TALK.search(t):
        return False, "hook_talk", words
    if repo_chore(prompt):
        return False, "repo_chore", words
    return True, "jev_design" if DESIGN.search(t) else "jev_word", words


def recent_words(state):
    """Jev words that fired in this session within the last WINDOW prompts, from the session state."""
    return {w for n, ws in state.get("fires", []) if state.get("n", 0) - n < WINDOW for w in ws}


def build_line(prompt, permission_mode, recent):
    """True when the reminder adds the build line: a build word beside a Jev word in this message or one that fired in
    the last WINDOW prompts; in plan mode a Jev word in this message or in that window is enough. Handbacks and
    continuation summaries never add it."""
    if not isinstance(prompt, str) or HANDBACK.search(prompt) or CONTINUATION.search(prompt):
        return False
    jev = bool(jev_words(prompt)) or bool(recent)
    if permission_mode == "plan":
        return jev
    return jev and bool(BUILD.search(topic_text(prompt)))


def step(state, prompt, rule):
    """One prompt through the rule, advancing the session state. The hook and score_rules.py both call this, so the
    window is computed one way. Every prompt the hook sees advances n, handbacks and notifications included."""
    state = {"n": state.get("n", 0), "fires": list(state.get("fires", []))}
    recent = recent_words(state)
    fire, reason, words = decide(prompt, rule, recent)
    state["n"] += 1
    if fire:
        state["fires"] = (state["fires"] + [[state["n"], words]])[-50:]
    return fire, reason, words, state
