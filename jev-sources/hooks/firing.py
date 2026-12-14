"""When the reminder fires. decide() is used by the hook, the scoring script and the tests, so the rule that was
measured is the rule that runs. Candidate rules were fixed on 2026-10-14 before any labels existed."""
import json, os, re
import jev_terms
from jev_terms import JEV, JEV_ID, HANDBACK, DESIGN, BUILD, topic_text, repo_chore, asks_request

CONTINUATION = re.compile(r"^\s*This session is being continued from a previous conversation", re.I)
# Jev 1.14 terms today's JEV pattern misses ("Box" alone is a common word, so only the compound counts).
EXTRA = re.compile(r"\bbox (primitive|question)s?\b|\btypesafe-danger-zone[\w-]*", re.I)
# skip_mentions (step 4.8, tuned on the firing set's development half): skip_continuations, quiet on kinds of message
# that only mention Jev. A status note relayed from another session, opening the message in a relay shape (fix round 2:
# "from the/another/other/a <name> session", "relaying ...", "<name> session's note" or "<name> session update:"; a
# message about "this session" is not a relay):
_LEAD = r"^\s*(?:<pasted_content[^>]*>\s*)?"
_OTHER = r"(?:the|another|other|a|an|a different|the other|that)\s+(?:[\w-]+\s+){0,2}?"
NOTE = re.compile(_LEAD + r"(?:(?:[^\n.:]{0,40}?\b(?:notes?|status|updates?|messages?|fyi|heads[- ]up|word)\s+)?from\s+"
                  + _OTHER + r"sessions?\b|relay(?:ing|ed)\b|"
                  r"(?!(?:this|my|our|the|current|same)\b)[\w-]+(?:\s+[\w-]+)?\s+session(?:'s|’s)?\s+"
                  r"(?:notes?|status|updates?|messages?)\b|"
                  # fix round 3: "other session left a note: ..."
                  r"(?:(?:the|another|other|a|that)\s+)?(?:other\s+|[\w-]+\s+)?session\s+(?:left|sent|dropped|posted)\s+"
                  r"(?:a\s+|this\s+)?(?:notes?|messages?|updates?)\b)", re.I)
# talk about this skill's own hooks (the reminder, the dispatch check, "the jev-sources hook"), unless it asks to make one
HOOK_TALK = re.compile(r"\b(?:(?:docs |jev )?reminder hooks?|dispatch (?:hooks?|checks?)|jev[- ]sources(?: \w+)? hooks?|"
                       r"jev-prompt-reminder|jev-dispatch-check)\b", re.I)
MAKE_HOOK = re.compile(r"\b(?:write|add|build|create|make|implement|set up)\b[^.?!\n]{0,40}\bhooks?\b", re.I)
HOOK_RULES = ("examples",)  # the free rule, applied behind the hook's base (see _base): it asks Jev nothing
INTENT_RULES = ("intent-docs", "intent-router")  # prototype 7: Jev questions over the message, behind a base rule
RULES = ("current", "skip_continuations", "needs_design_word", "once_per_topic", "combined", "skip_mentions") + HOOK_RULES + INTENT_RULES
ROUTER_PLAIN = 0.7  # companion Noul from which the reminder states the router's area plainly; below it (and at or over
# the prompt cutoff) the area is worded as a suggestion. Wording only: not a hook_cutoffs.json slot, never changes a fire.
DETAIL = {}  # what the last intent rule saw (values, and the area the router names); the reminder reads it
# Cutoffs, settings and the base rule of every built rule; read at each decision, never from the environment.
CUTOFFS_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "hook_cutoffs.json")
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


def decide(prompt, rule="current", recent=frozenset(), hook="prompt"):
    """(fire, reason, words). recent: Jev words that fired in this session within the last WINDOW prompts."""
    if rule not in RULES:
        raise ValueError(f"unknown rule {rule!r}")
    DETAIL.clear()  # what an earlier decision in this process saw never reaches this one
    if not isinstance(prompt, str):
        return False, "handback", []
    built = rule in HOOK_RULES or rule in INTENT_RULES
    if HANDBACK.search(prompt) and not (built and hook == "dispatch"):  # the dispatch check refuses handbacks too
        return False, "handback", []
    if rule == "skip_mentions":
        return _skip_mentions(prompt)
    if rule in HOOK_RULES:
        return _free_rule(prompt, rule, hook, recent)
    if rule in INTENT_RULES:
        return _intent_rule(prompt, rule, hook, recent)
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


def _cutoffs_file():
    with open(CUTOFFS_PATH, encoding="utf-8") as f:
        return json.load(f)


def _dispatch_refuses(prompt):
    """The dispatch check's shipped rule (jev-dispatch-check.py with JEV_DISPATCH_RULE unset), from the one function
    both call, jev_terms.dispatch_refusal: (refuses, reason, words)."""
    t = topic_text(prompt)
    words = sorted(set(jev_words(prompt)) | {m.group(0).lower() for m in JEV_ID.finditer(t)})
    refuses, reason = jev_terms.dispatch_refusal(prompt)
    return refuses, reason, words


def _base(prompt, hook, recent, conf):
    """Where a built rule may run. Dispatch hook: where the shipped dispatch rule refuses, so a rule only ever turns a
    refusal into an allow and judges every refusal. Prompt hook: where hook_cutoffs.json's intent_base fires
    (skip_mentions), which must name a rule that asks Jev nothing."""
    if hook == "dispatch":
        return _dispatch_refuses(prompt)
    base = conf["intent_base"]
    if base not in RULES or base in INTENT_RULES:
        raise ValueError(f"intent_base must name a rule that asks Jev nothing, not {base!r}")
    return decide(prompt, base, recent, hook)


def _intent_rule(prompt, rule, hook, recent):
    """Prototype 7. Runs only where the hook's base fires (_base: the shipped refusal on the dispatch hook,
    hook_cutoffs.json's intent_base on the prompt hook), then asks Jev about the
    message with the rule's settings from that file: intent-docs fires when its one Noul clears its cutoff,
    intent-router on its companion Noul alone (the Choice only names the area, and only when its top probability
    clears router_top). Cutoffs are the rule's entries for this hook, every slot CUTOFF_SLOTS names read as a number
    before any request (a missing one raises KeyError, one that is not a number TypeError or ValueError). Any Jev
    failure keeps the base's answer. The values go in DETAIL."""
    DETAIL.clear()
    conf = _cutoffs_file()
    fire, reason, words = _base(prompt, hook, recent, conf)
    if not fire:
        return fire, reason, words
    import hook_rules
    settings = conf["settings"][rule]
    # every slot the rule's freeze_hash covers, as a number, before any request: a missing one raises KeyError
    cuts = {s: float(conf["cutoffs"][rule][hook][s]) for s in hook_rules._client().CUTOFF_SLOTS[rule]}
    if rule == "intent-docs":
        cut = cuts["intent_docs"]
        got = hook_rules.intent_docs(prompt, settings)
        clears = got is not None and got["intent_docs"] >= cut
        slot = "intent_docs"
    else:
        cut, top = cuts["router_companion"], cuts["router_top"]
        got = hook_rules.intent_router(prompt, settings)
        clears = got is not None and got["companion"] >= cut
        slot = "router_companion"
        if got is not None:
            # the area is named only where the companion cleared too: a Choice is acted on only when its Noul says yes
            got = dict(got, area=got["area"] if clears and got["top"] >= top else None)
    if got is None:  # Jev gave no answer (logged by the client): the base's answer stands
        return fire, reason, words
    DETAIL.update(got)
    return (True, reason, words) if clears else (False, slot + "_below", words)


def _free_rule(prompt, rule, hook, recent=frozenset()):
    """Fire only where the hook's base fires (_base) and the rule's value for the message clears this hook's cutoff in
    hook_cutoffs.json (a missing slot raises KeyError, before the value is computed)."""
    conf = _cutoffs_file()
    fire, reason, words = _base(prompt, hook, recent, conf)
    if not fire:
        return fire, reason, words
    import hook_rules
    cut = float(conf["cutoffs"][rule][hook][rule])
    hook_rules.FALLBACKS.clear()  # only this decision's fallback is logged
    value = getattr(hook_rules, rule)(topic_text(prompt))
    return (True, reason, words) if value >= cut else (False, rule + "_below", words)


def take_fallbacks():
    """Why the last free-rule decision fell back (examples: no meaning model or bank), emptied on read; each hook
    logs one jev_fallback line per reason."""
    import hook_rules
    out = list(hook_rules.FALLBACKS)
    hook_rules.FALLBACKS.clear()
    return out


def _skip_mentions(prompt):
    t = topic_text(prompt)
    # fix round 3: this skill's name (Jev Sources) counts as a Jev word again, as today; quieting it added nothing on the
    # development half
    words = sorted(set(jev_words(prompt)) | {m.group(0).lower() for m in JEV_ID.finditer(t)})
    if not words:
        return False, "no_jev_word", []
    if CONTINUATION.search(prompt):
        return False, "continuation", words
    if NOTE.search(prompt) and not asks_request(t):  # a request inside the note still fires
        return False, "relayed_note", words
    if HOOK_TALK.search(t) and not MAKE_HOOK.search(t):
        return False, "hook_talk", words
    if repo_chore(prompt, clauses=True):  # task 8 fix round 2: the clause rule is the prompt hook's only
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
