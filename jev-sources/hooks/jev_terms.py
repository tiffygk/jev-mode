"""Shared patterns for the jev-sources hooks. The claim patterns (CLAIM, DESIGN, RELAY, WEAK, source_read)
serve an optional reply checker that is not shipped here."""
import re
from datetime import datetime, timezone
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))  # this install's jev-sources folder; realpath, since hooks are often symlinked into ~/.claude/hooks

# A Jev term. "choice", "score" and "state" alone are common words, so they count only in compounds.
_JEV_CI = re.compile(r"\b(jevs?|jevaluate[\w-]*|nouls?)\b|\b(choice|score)s? (primitive|question)s?\b", re.I)
# "typesafe" (TypeScript) and "system one" (Kahneman) are common in other senses: match the product names by case.
_JEV_CS = re.compile(r"\b(TypeSafe|System One)\b")


class _Jev:
    def search(self, s):
        return _JEV_CI.search(s) or _JEV_CS.search(s)

    def finditer(self, s):
        return sorted(list(_JEV_CI.finditer(s)) + list(_JEV_CS.finditer(s)), key=lambda m: m.start())


JEV = _Jev()
# Words that turn a mention into a design claim.
CLAIM = re.compile(r"\b(must|requires?|required|incorrect|not supported|unsupported|one (call|request)|(its|their) own (call|request)|in (one|a single) (call|request)|batch(ed)? (all|every)|per (request|call|candidate|passage|pair)|can'?t|cannot|not allowed|only works|has to|needs? to)\b", re.I)
# How Jev works, as opposed to a project or a rating: a claim needs one of these too.
DESIGN = re.compile(r"\b(nouls?|state|requests?|calls? per|per call|questions?|options?|levels?|criteria|instructions|thresholds?|confidence|primitives?|batch\w*|tokens?|passages?|candidates?|fan.?out|pinned model|model (version|id)s?|jev-\d+\.\d+)\b", re.I)
# A relayed subagent finding.
RELAY = re.compile(r"\b(reviewer|gate|subagent|agent|panel)s?\b\W+(?:\w+\W+){0,3}(says|said|found|flags?|flagged|claims?|reports?|calls? it|blocked)\b", re.I)
# Weaker Jev context, counted only beside a relayed finding ("the gate says one call per passage is wrong").
WEAK = re.compile(r"\b(cookbooks?|primitives?|state|passages?|candidates?|one call)\b", re.I)
# Evidence that a source was opened, checked per tool call (see source_read).
READ_PY = re.compile(r"jev-sources/scripts/read\.py")
SRC_PATH = re.compile(r"jev-sources(-data)?/(docs|cookbooks|patterns)/|(_plans|TypeSafe)/(docs|cookbooks|patterns)/")
WEB = re.compile(r"docs\.typesafe\.ai")


def source_read(name, inp):
    """True when this tool call opened a TypeSafe source: read.py, a Read of a source file, or a web read of the docs."""
    inp = inp or {}
    if name == "Bash":
        c = inp.get("command") or ""
        return bool(READ_PY.search(c) or (WEB.search(c) and re.search(r"agent-browser|curl|defuddle", c)))
    if name == "Read":
        return bool(SRC_PATH.search(inp.get("file_path") or ""))
    if name == "WebFetch":
        return bool(WEB.search(inp.get("url") or ""))
    return False


def strip_code(text):
    return re.sub(r"```.*?```|`[^`\n]*`", " ", text, flags=re.S)
MARKER = "JEV-SOURCES:"
# A brief that makes no claim about Jev may carry this line instead (the dispatch check allows it and logs it).
OPTOUT = re.compile(r"^NO-JEV-CLAIMS:[ \t]*(\S.*)$", re.M)
BRIEF = ("JEV-SOURCES: before any finding, run "
         f"`python3 {ROOT}/scripts/jev.py \"<the question, in your words>\" --docs-words \"<the same question in the docs' words>\"` "
         "(it routes the question twice) and read what it prints; quote verbatim, give path#heading, label reference rule, pattern, cookbook example, "
         "sdk reference or vendor claim; quotation marks only for the docs' words; your own text and the user's go in backticks; "
         "findings without this are unverified.")

# Words that start a build or a plan ("plan" only as a verb), and the reminder line they add beside a Jev word.
BUILD = re.compile(r"\b(build|building|implement\w*|set up|migrat\w*|planning|plan (?:it|this|that|the|out|for))\b", re.I)
BUILD_LINE = (" If this starts a build or plan: run jev.py with one --also per part the build needs, and give each builder "
              "subagent the JEV-SOURCES line with questions for its own part and the path#heading sections already found for it "
              "(SKILL.md, \"Building\").")


def sentences(text):
    return [x for x in re.split(r"(?<=[.!?])\s+|\n+", text) if x.strip()]


def same_sentence(text, a, b):
    return any(a.search(x) and b.search(x) for x in sentences(text))


def near(text, a, b, window=80):
    for m in a.finditer(text):
        lo, hi = max(0, m.start() - window), m.end() + window
        if b.search(text[lo:hi]):
            return True
    return False


def log(name, line):
    if "session=None" in line and not os.environ.get("JEV_HOOK_LOG_TESTS"):
        return  # test runs and hand-piped JSON carry no session id; keep them out of the retire count
    try:
        with open(os.path.join(os.path.expanduser(os.environ.get("JEV_HOOK_LOG_DIR") or "~/.claude/hooks"), f"{name}.log"), "a", encoding="utf-8") as f:
            f.write(f"{datetime.now().isoformat(timespec='seconds')} {line}\n")
    except OSError:
        pass


def data_dir():
    return os.path.expanduser(os.environ.get("JEV_SOURCES_DATA") or "~/.claude/jev-sources-data")


def private_dirs(path):
    """Make path and every missing folder above it owner-only: the client's own code (scripts/jev_client.py
    _private_dirs), so the hooks' folders and the client's log folder are made one way."""
    scripts = os.path.join(ROOT, "scripts")
    if scripts not in sys.path:
        sys.path.insert(0, scripts)
    import jev_client
    jev_client._private_dirs(path)


FIELD_CAP = 300
WORD_CAP, WORDS_CAP = 40, 10


def cap_words(words):
    """What the log and the session state keep of a message's Jev words: at most WORDS_CAP words of WORD_CAP characters.
    Applied where they are written; the decision is made on the full list."""
    return [w[:WORD_CAP] for w in words[:WORDS_CAP]]


def log_event(name, **fields):
    """Append one JSON line to <data>/logs/<name>.jsonl, readable by the owner only. Text fields are cut to FIELD_CAP
    characters. Skipped when JEV_LOG=off or there is no session id (test runs and hand-piped JSON); never raises."""
    if os.environ.get("JEV_LOG") == "off":
        return
    if fields.get("session") is None and not os.environ.get("JEV_HOOK_LOG_TESTS"):
        return
    try:
        d = os.path.join(data_dir(), "logs")
        private_dirs(d)  # a folder made before this version keeps its old mode otherwise
        fields = {k: v[:FIELD_CAP] if isinstance(v, str) else v for k, v in fields.items()}
        rec = {"ts": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), **fields}
        fd = os.open(os.path.join(d, name + ".jsonl"), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        os.fchmod(fd, 0o600)  # the open mode applies only when the file is created
        with os.fdopen(fd, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec) + "\n")
    except Exception:
        pass


# Talk about this skill's own tooling (route.py, the hooks, topics.json), not about how Jev works.
TOOLING = re.compile(r"route\.py|read\.py|refresh\.sh|build_index|topics\.json|sections\.jsonl|SKILL\.md|jev-sources|"
                     r"\b(stop|dispatch|reminder|claim)[- ]hook|\bhooks?\b.{0,40}\b(fired|held|false alarm)", re.I)


# Step 4.8 (2026-11-30), tuned on the firing set's development half. A snake-case jev_ name in code (jev_client,
# jev_tagger) names Jev code; an all-caps setting (JEV_LOG) names this skill's tooling and doesn't count.
JEV_ID = re.compile(r"\bjev_[a-z]\w*")
# A repo chore (fix rounds 2 and 3): the message's main ask is a chore verb, and nothing else in it asks for work on
# something that calls Jev. The text is split into pieces (sentences, then clauses joined by a comma, "and", "then",
# "but" or "so"); each piece is read from its first word, after fillers ("please", "can you", "then", "first"):
# - a chore piece opens with a chore ask: rebase, squash, cherry-pick, merge (of a PR, branch or main, not "merge in"),
#   push, commit, tag a release, delete branches or tags, re-run or re-check CI, update the git remotes, fix the lint,
#   write release notes, bump a tool's version, open a PR with no clause on what it does, rename, or move files into a
#   folder; or it is a question about CI, a build or a deploy's status. Round 3: except for rename and move, a chore
#   piece whose Jev words name more than repo material ("merge the jev tagger with the router", "push a fix for the jev
#   timeout") is work, not a chore;
# - an admin piece opens with an instruction about the report or the limits (report, list, output, skip, don't, wait);
# - a piece that opens with an article, pronoun, preposition or question word describes; it asks for work when it holds
#   a work verb that is rarely a noun ("if not fix the classifier"), a need or a problem (should, needs, broken, wrong) or a Jev word that
#   names something other than repo material ("the jev PR", "the jev module" are repo material; "the jev tagger" is not);
# - a piece that opens with a work verb (WORK) asks for work, whatever it names: the message holds a Jev word, so "then
#   wire the tagger in" is Jev work (round 3); a piece opening with any other word asks for work when it names Jev or
#   points back with "it" or "them".
# A purpose clause ("so the router can import it") is work too. Bare nouns (PR, branch, release, deploy, workflow,
# commit) never make a chore on their own.
_MOVE = (r"(?:move|mv|relocate)\b[^.?!\n]{0,60}?\b(?:in|into|to|under)\s+(?:(?:the|a|an)\s+)?"
         r"(?:\S*/(?=[\s,.;:)]|$)|[\w-]+\s+(?:folder|directory|dir)\b|archive\b)")
RENAME_OR_MOVE = re.compile(r"renam\w*|" + _MOVE, re.I)
CHORE_OPEN = re.compile(
    r"(?:rebas\w*|squash\w*(?:[- ](?:and[- ])?merg\w*)?|cherry[- ]?pick\w*|merg(?:e|ing)\b(?!\s+in\b)(?![^.?!\n]*\binto one\b)|"
    r"push|commit\b|renam\w*|"
    r"tag\b[^.?!\n]{0,30}\b(?:releases?|versions?|v\d)|"
    r"(?:delete|remove|prune|clean up)\b[^.?!\n]{0,40}\b(?:branch(?:es)?|tags)\b|"
    r"(?:re-?run|re-?trigger|re-?check|restart)\b[^.?!\n]{0,20}\b(?:ci|checks|builds?|pipelines?|workflows?|jobs?|actions)\b|"
    + _MOVE + r"|"
    r"(?:update|fix|change|set)\b[^.?!\n]{0,20}\b(?:git )?remotes?\b|"
    r"fix\b[^.?!\n]{0,10}\blint\w*|"
    r"(?:write|draft|generate)\b[^.?!\n]{0,20}\b(?:release notes|changelogs?)\b|"
    r"(?:update|bump)\b[^.?!\n]{0,10}\b(?:node|python|ruby|go|java|npm|pnpm|yarn|pip|runner|actions?)\b[^.?!\n]{0,10}\bversions?\b|"
    r"open (?:a|the) (?:pr|pull request)\b(?!\s+(?:that|which|to|with|adding|for|on)\b))", re.I)
STATUS_Q = re.compile(r"^(?:is|are|did|does|has|have|was|were|whats|what's|what is)\b.*\b(?:ci|checks|builds?|pipelines?|"
                      r"deploy\w*|merged?|workflows?|actions)\b", re.I)
ADMIN = re.compile(r"(?:report|list|output|skip|don'?t|do not|never|wait|leave|stop|return|say|tell me|show|"
                   r"no (?:other )?(?:changes|edits)|done when)\b", re.I)
DESCRIBE = re.compile(r"(?:the|a|an|this|that|these|those|my|our|your|its|their|one|each|every|all|some|any|no|both|it|"
                      r"it'?s|we|we'?re|we'?ve|i|i'?m|i'?ve|you|they|there|ci|jev|including|included|once|after|before|"
                      r"when|if|since|because|as|while|until|in|on|for|from|with|without|of|at|by|plus|or|but|what|"
                      r"which|who|why|how|where|not|only|\d+)\b", re.I)
# a verb that asks for work on something (round 3): opening a piece, or anywhere in a describing piece
WORK = re.compile(r"\b(?:fix|debug|review|add|wire|build|make|write|change|update|refactor|implement|extend|evaluate|rate|"
                  r"test|check|verify|get|handle|clean|rework|port|ship|deploy|improve|replace|tighten|loosen|look|"
                  r"investigate|figure|find|audit|have a look|take a look|see|try|tune|adjust|swap|hook|integrate|connect|"
                  r"call|use|support|teach|train|score|label|route|retry|validate|harden|speed|optimi[sz]e|rewrite|redo|"
                  r"finish|complete|split|combine|merge|push|squash|commit|move|put|set|teach|keep|run|create|open|"
                  r"remove|delete|drop|stop|let)\b", re.I)
# WORK inside a describing piece: only the verbs that are rarely nouns ("the jev classifier test file", "one commit
# touched the jev module" describe; "if not fix the classifier" asks)
WORK_IN_DESCRIBE = re.compile(r"\b(?:fix|debug|add|wire|build|make|write|refactor|implement|extend|evaluate|rate|verify|"
                              r"get|handle|clean|rework|port|ship|deploy|improve|replace|tighten|loosen|investigate|figure|"
                              r"find|audit|have a look|take a look|try|tune|adjust|swap|integrate|connect|teach|train|"
                              r"validate|harden|optimi[sz]e|rewrite|redo|finish|split|combine|create|remove|delete)\b", re.I)
FILLER = re.compile(r"^(?:(?:please|pls|also|just|now|then|and|so|first|next|finally|ok|okay|go ahead and|"
                    r"(?:can|could|would) (?:you|u))\b[\s,]*)+", re.I)
# round 3: a subordinate clause is its own piece ("squash merge the jev PR after you debug the retry logic")
_SPLIT_HEAD = r"(?<=[.?!;:])\s+|\n+|,\s*(?:and\s+|then\s+|but\s+)?|"
_SPLIT_WORD = r"\s+(?:and then|and|then|but|so that|so|& |after|before|once|when|until|while|if)\s+"
_SPLIT_FAST = re.compile(_SPLIT_HEAD + r"(?<!\s)" + _SPLIT_WORD, re.I)
_SPLIT_WORD_RE = re.compile(_SPLIT_WORD, re.I)
_WS = re.compile(r"\s")


class _Split:
    """The clause splitter as one regex (_SPLIT_HEAD + _SPLIT_WORD) would split, in linear time. A whitespace run that
    ends in no joining word used to be retried from every character in it (quadratic on a long run). Here a word
    separator may start only at the start of a run; the one other place the single regex could start one, right after a
    newline block that opens a run, is tried once by hand. Output is identical to the single regex's re.split."""

    def split(self, text):
        out, last = [], 0
        while True:
            m = _SPLIT_FAST.search(text, last)
            if not m:
                break
            out.append(text[last:m.start()])
            last = m.end()
            if text[m.start():last].strip("\n") == "" and (m.start() == 0 or not _WS.match(text, m.start() - 1)):
                m2 = _SPLIT_WORD_RE.match(text, last)  # "\n  and x": the newline block, then the word separator
                if m2:
                    out.append("")
                    last = m2.end()
        out.append(text[last:])
        return out


SPLIT = _Split()
# a purpose clause: "so the router can import it", "so it handles refunds", "in order to"
PURPOSE = re.compile(r"(?<=\w) (?:so|so that) (?!far\b|on\b|forth\b|much\b|many\b)\w+|\bin order to\b", re.I)
# a commit message in quotes belongs to the commit ("commit and push, message 'jev labeler wip'")
COMMIT_MSG = re.compile(r"(?:\bmessage|\bmsg|-m)\s*[:=]?\s*(['\"])[^'\"\n]*\1", re.I)
# a need or a problem in a describing piece ("is named wrong" names a rename)
NEED = re.compile(r"\b(?:should|needs?|must|has to|have to|want\w*|let'?s|broken|bug(?!\s?fix)|buggy|(?<!named )wrong|"
                  r"mislabel\w*|crash\w*|tim(?:es|ing) out|error\w*|doesn'?t|won'?t|isn'?t|not working|drops?|"
                  r"sends? everything|slow|leak\w*|flak\w*)\b", re.I)
# a Jev word naming repo material, not a component that calls Jev, or what a commit or PR touched
JEV_REPO = re.compile(r"\bjev(?:[- ]\w+)?\s+(?:prs?|pull requests?|branch(?:es)?|repo\w*|modules?|services?|changes|"
                      r"commits?|fix(?:es)?|ones?|experiments?|tests?|test files?|files?|fixtures|notebooks?|templates?|"
                      r"folders?|code|deploy\w*|releases?|tags?)\b|"
                      r"\btouch\w*\s+(?:the\s+)?jev(?:[- ]\w+)?(?:\s+\w+)?", re.I)  # what a commit or PR touched
POINTER = re.compile(r"\b(?:it|them)\b", re.I)


def _jev_beyond_repo(piece):
    """A Jev word or jev_ name in the piece that is not part of a mention of repo material."""
    rest = JEV_REPO.sub(" ", piece)
    return bool(JEV.search(rest) or JEV_ID.search(rest))


def _piece_kind(piece):
    """chore, admin or ok for a piece that asks for no work on something that calls Jev; ask otherwise."""
    p = FILLER.sub("", piece.strip(" \t,;:-()\"'")).strip()
    if not p:
        return "ok"
    if CHORE_OPEN.match(p) and (RENAME_OR_MOVE.match(p) or not _jev_beyond_repo(p)):
        return "chore"
    if STATUS_Q.match(p) and not NEED.search(p) and not _jev_beyond_repo(p):  # "did CI pass on the jev PR?"
        return "chore"
    if ADMIN.match(p):
        return "admin"
    if WORK.match(p):
        return "ask"
    if DESCRIBE.match(p):
        return "ask" if NEED.search(p) or WORK_IN_DESCRIBE.search(p) or _jev_beyond_repo(p) else "ok"
    return "ask" if JEV.search(p) or JEV_ID.search(p) or POINTER.search(p) else "ok"


def repo_chore(text, clauses=False):
    """True when the text's main ask is a repo chore and nothing else in it asks for work on something that calls Jev.
    clauses=True (the prompt hook only, task 8 fix round 2): a piece after a chore piece counts as work unless it opens
    with a chore or admin word or by describing."""
    text = COMMIT_MSG.sub(" ", text)
    t = topic_text(text)
    if DESIGN.search(t) or BUILD.search(t) or PURPOSE.search(t):
        return False
    pieces = [x for x in SPLIT.split(strip_code(text)) if x and x.strip()]
    kinds = [_piece_kind(x) for x in pieces]
    if clauses and "chore" in kinds:
        for j in range(kinds.index("chore") + 1, len(kinds)):
            p = FILLER.sub("", pieces[j].strip(" \t,;:-()\"'")).strip()
            if kinds[j] == "ok" and p and not DESCRIBE.match(p):  # a piece that opens by describing asks nothing
                kinds[j] = "ask"
    return "chore" in kinds and "ask" not in kinds


# a request inside a relayed note: a task verb opening a sentence or clause (after a comma too, round 3), or after
# "please" or "can/could/would you"
REQUEST = re.compile(r"(?:^|[.:;!?,]\s*|\bplease\s+|\b(?:can|could|would) you\s+)(?:fix|review|debug|add|change|extend|write|"
                     r"refactor|audit|implement|build|make|wire|evaluate|investigate|explain|improve|replace|integrate|rate|"
                     r"update|take a look|have a look|look (?:at|into)|check|test|verify)\b", re.I)


def asks_request(text):
    """True when the text asks for a task in so many words (REQUEST)."""
    return bool(REQUEST.search(text.strip()))

# 2026-10-06: messages that are subagent reports or task notifications, not the user's words.
HANDBACK = re.compile(r"^\s*(Another Claude session sent a message:\s*)?(<agent-message\b|<task-notification>|\[SYSTEM NOTIFICATION)", re.I)


FILE_NAME = re.compile(r"\.(jq|json|jsonl|md|py|sh|txt|yml|yaml|html|log)$")


def topic_text(text):
    """The brief's own words: drops code spans, file paths and quoted identifiers (plan names, slugs),
    where a Jev word names a folder or a plan rather than the task (2026-10-06: 3 refusals in one session)."""
    t = strip_code(text)
    # the repo's own name ("jev-mode", "jev-mode-eval", spoken "Jev mode") names a folder, not Jev. Whole words only:
    # "Jev model" and "Jev modes" stay (2026-10-08 review: the first version erased them, so a real brief got past the
    # dispatch check). A bare "Jev mode" meaning Jev's modes is dropped too; any other Jev word still counts.
    t = re.sub(r"\bjev(?:-mode(?:-\w+)*|\s+mode)(?!\w)", " ", t, flags=re.I)
    # a quoted span counts as an identifier when it is one token holding - _ or / ("plan-name", 'a/b'); the bounded,
    # non-overlapping pattern keeps this linear (the first version backtracked: 38 s on a 200k-char unclosed quote)
    t = re.sub(r"([\"'])([^\"'\s]{1,200})\1", lambda m: " " if re.search(r"[-_/]", m.group(2)) else m.group(0), t)
    ws = t.split()
    # a file name is dropped, but only that piece of a comma- or semicolon-joined word ("Jev,state.json" keeps Jev)
    ws = [p for w in ws for p in (re.split(r"(?<=[,;])", w) if FILE_NAME.search(w.strip(".,;:()[]\"'")) else [w])]
    drop = [is_path(w) or bool(FILE_NAME.search(w.strip(".,;:()[]\"'"))) for w in ws]
    for i in range(1, len(ws)):   # a path with spaces splits into pieces: a slashed piece right after a path piece is one too
        if drop[i - 1] and "/" in ws[i]:
            drop[i] = True
    return " ".join(w for w, d in zip(ws, drop) if not d)


def is_path(w):
    """A slashed token is a path piece unless it reads like a name pair: "Jev/TypeSafe" and "Jev/System" name Jev
    (2026-10-06: dropping every slashed word let "Rate how well this repo uses Jev/TypeSafe" past the check)."""
    if "/" not in w:
        return False
    w = w.strip(".,;:()[]\"'")
    if w[:1] in "~/." or w.count("/") > 1 or re.search(r"\.\w{1,5}$", w):
        return True
    return any(not x or x.islower() or re.search(r"[-_\d]", x) for x in w.split("/"))


def dispatch_refusal(prompt):
    """The dispatch check's shipped rule, one copy for jev-dispatch-check.py and the built rules' dispatch base
    (firing._dispatch_refuses): (refuses, reason). It refuses a brief about Jev (a jev_ name in code counts) that
    carries neither the JEV-SOURCES line nor a NO-JEV-CLAIMS line and is not a repo chore; otherwise the reason is
    not_jev, allow, optout or chore, the decision the check logs."""
    t = topic_text(prompt)
    if not (JEV.search(t) or JEV_ID.search(t)):
        return False, "not_jev"
    if MARKER in prompt:
        return False, "allow"
    if OPTOUT.search(prompt):
        return False, "optout"
    if repo_chore(prompt):  # a CI, version-control or file-move chore that only mentions Jev (step 4.8)
        return False, "chore"
    return True, "refused"
