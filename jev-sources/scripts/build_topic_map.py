#!/usr/bin/env python3
"""Write topics.json, the complete topic map route.py reads.

  python3 scripts/build_topic_map.py      # from the library JEV_SOURCES_DATA names

It keeps the hand-kept entries of topics.json (every entry whose name has no "(page: <path>)" ending), in order,
then adds one entry for each library page those entries leave out; the generated entries are rebuilt from the
library each time, so a page a refresh renamed or deleted leaves no entry behind. A new entry's terms come from the
page alone: its title, its headings and the words it uses often that few other pages use. Its one path is the bare
page, so route.py takes the page's best-scoring section for the question (the topic map's existing rule for a bare
path). topics.json records `_built_from`, the sha256 of the library's sections.jsonl, so the tests that compare the
map with a library's pages find that library. Nothing here reads past questions. Rebuild after a refresh; never edit topics.json by hand.
"""
import hashlib, json, os, re, sys
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from paths import CODE, DATA

MAX_PAGES = 3      # a term may appear on at most this many of the library's ~150 pages: rarer words name a page's topic
MIN_LEN = 4        # shorter words (api, sdk, run) are too common in questions to name one page
MIN_BODY_TF = 3    # a word only in the body must recur this often in the page: once is incidental, not its topic
MIN_HEAD_TF = 2    # a heading word must also recur in the page; a one-off heading word ("probably") is phrasing, not topic
MAX_TERMS = 8      # terms per entry, title first, then headings, then body: enough to catch rewordings, few enough to read
# An SDK page's terms count only when the question names its language: "exceptions" in a question about Python's SDK
# points at the Python exceptions page, and the same word elsewhere does not. The names are the docs' own titles
# ("TypeSafe Python SDK", "JavaScript SDK"; the JavaScript pages document TypeScript types).
LANG = {"sdk__python": "python", "sdk__javascript": "javascript|typescript"}
# An SDK page's title names what it documents (Class: Image, Exceptions), so its title words skip the MAX_PAGES limit,
# but not the language itself (the gate already asks for it: as a term it fired on every question naming the language)
# nor a word on more than this many pages (typesafe, question, answers: words nearly every page uses).
SDK_TITLE_MAX_PAGES = 60
# Nor a title word more than this share of its own language's pages use (client, on 10 of the 14 Python pages): it
# names that SDK, not the page, and with the gate it fires on most questions about the language.
SDK_TITLE_MAX_SHARE = 0.5
KIND_PREFIX = re.compile(r"^(?:Class|Interface|Function|Variable|Type Alias):\s*")
STOP = set("""a an the of to in on for is are be it i we you can do does how what should with and or this that my our
your their them they then than when where which while will would could into from about also only each other more most
some such these those there here have has had been being were was not but just like very much many over under""".split())
WORD = re.compile(r"[a-z][a-z0-9]*(?:[-_][a-z0-9]+)*")


def clean(text):
    """Page text without link targets, bare URLs or HTML tags: slugs and addresses are not words a question uses."""
    text = re.sub(r"\]\([^)]*\)", "]", text)
    text = re.sub(r"https?://\S+", " ", text)
    return re.sub(r"<[^>\n]{1,200}>", " ", text).lower()


def words(text):
    return [w for w in WORD.findall(text) if len(w) >= MIN_LEN and w not in STOP and not re.search(r"\d", w)]


def title_of(rows):
    t = KIND_PREFIX.sub("", rows[0]["heading"])
    return re.sub(r"<[^>]*>|\(\)", "", t).strip()


def lang_of(path):
    return next((v for k, v in LANG.items() if k in path), None)


def word_rx(w):
    """A word and its plural (retry, retries; error, errors)."""
    if w.endswith("ies"):
        return re.escape(w[:-3]) + "(?:y|ies)"
    if w.endswith("s") and not w.endswith("ss"):
        return re.escape(w[:-1]) + "(?:s|es)?"
    return re.escape(w) + "(?:s|es)?"


def term_rx(term):
    parts = term.split()
    return "[\\s-]+".join([re.escape(p) for p in parts[:-1]] + [word_rx(parts[-1])])


def library(lib):
    """(pages: path -> its index rows, text: path -> cleaned text) for every page sections.jsonl names."""
    pages = {}
    for l in open(os.path.join(lib, "sections.jsonl"), encoding="utf-8"):
        r = json.loads(l)
        pages.setdefault(r["path"], []).append(r)
    text = {}
    for p, rows in pages.items():
        lines = open(os.path.join(lib, p), encoding="utf-8").read().split("\n")
        text[p] = clean("\n".join("\n".join(lines[r["line_start"] - 1:r["line_end"]]) for r in rows))
    return pages, text


def terms_for(path, rows, text, df, page_count, lang_df=None):
    """The page's terms, best first: its title (as a phrase, then its words), its heading words, then the body words it
    repeats. A term on more than MAX_PAGES pages is left out, except an SDK page's own title words (SDK_TITLE_MAX_PAGES),
    which the language gate narrows, unless most of that language's pages use them (lang_df: word -> its share of
    the language's pages, SDK_TITLE_MAX_SHARE). A page left with no term keeps its title, so every page has an entry
    that can fire."""
    lang = lang_of(path)
    gate = set(lang.split("|")) if lang else set()
    title = title_of(rows)
    tw = words(title.lower())
    tf = Counter(words(text[path]))
    out = []
    def add(t):
        if t not in out:
            out.append(t)
    if len(title.split()) > 1 and not gate & set(title.lower().split()) and \
            (lang or page_count(title.lower()) <= MAX_PAGES):
        add(title.lower())
    for w in tw:
        if df[w] <= MAX_PAGES or (lang and w not in gate and df[w] <= SDK_TITLE_MAX_PAGES
                                  and (lang_df or {}).get(w, 0) <= SDK_TITLE_MAX_SHARE):
            add(w)
    heads = Counter(w for r in rows[1:] for w in words(r["heading"].lower()))
    for w in sorted(heads, key=lambda w: (-tf[w] / df[w], w)):
        if tf[w] >= MIN_HEAD_TF and df[w] <= MAX_PAGES:
            add(w)
    for w in sorted(tf, key=lambda w: (-tf[w] / df[w], w)):
        if tf[w] >= MIN_BODY_TF and df[w] <= MAX_PAGES:
            add(w)
    if not out:  # every title word is common across the library: the title itself still names the page
        out = [title.lower()]
    return out[:MAX_TERMS]


def _pages_and_terms(lib, today):
    pages, text = library(lib)
    df = Counter(w for p in pages for w in set(words(text[p])))
    def page_count(phrase):
        rx = re.compile(r"\b" + term_rx(phrase) + r"\b")
        return sum(bool(rx.search(text[p])) for p in pages)
    lang_df = {}
    for k in LANG:
        lp = [p for p in pages if k in p]
        c = Counter(w for p in lp for w in set(words(text[p])))
        lang_df[k] = {w: n / len(lp) for w, n in c.items()} if lp else {}
    covered = {p.split("#")[0] for t in today["topics"] for p in t["paths"]}
    return [(p, rows, terms_for(p, rows, text, df, page_count, next((v for k, v in lang_df.items() if k in p), None)))
            for p, rows in pages.items() if p not in covered]


def entry(path, rows, terms):
    alt = "(?:" + "|".join(term_rx(t) for t in terms) + ")\\b"
    lang = lang_of(path)
    match = f"(?=.*\\b(?:{lang})\\b)(?=.*\\b{alt})" if lang else alt
    return {"name": f"{title_of(rows)} (page: {path})", "match": match, "paths": [path]}


def build(lib, today):
    new = [entry(p, rows, terms) for p, rows, terms in _pages_and_terms(lib, today)]
    return {"_note": "Written by scripts/build_topic_map.py; never edit by hand. The hand-kept entries (names with no "
                     "'(page: ...)'), then one entry per page they leave out, its terms from the page's own title, "
                     "headings and distinctive words. route.py always reads this file.",
            "_built_from": hashlib.sha256(open(os.path.join(lib, "sections.jsonl"), "rb").read()).hexdigest(),
            "topics": list(today["topics"]) + new}


def probes(lib, today):
    """path -> a question made of the page's title words and its first term (and its language, for an SDK page):
    the test that every new entry fires and routes to its page."""
    out = {}
    for p, rows, terms in _pages_and_terms(lib, today):
        lang = lang_of(p)
        out[p] = " ".join(([lang.split("|")[0]] if lang else []) + [title_of(rows), terms[0]])
    return out


def coverage_problems(lib, topics_path=None):
    """One line for each page of the library's sections.jsonl that no topics.json entry names (a path may carry
    #heading), saying how to fix it. Empty when every page has an entry."""
    topics = json.load(open(topics_path or os.path.join(CODE, "topics.json"), encoding="utf-8"))["topics"]
    named = {p.split("#")[0] for t in topics for p in t["paths"]}
    pages = dict.fromkeys(json.loads(l)["path"] for l in open(os.path.join(lib, "sections.jsonl"), encoding="utf-8"))
    return [f"{p}: no topic map entry names this page; run scripts/build_topic_map.py" for p in pages if p not in named]


def main():
    full = json.load(open(os.path.join(CODE, "topics.json"), encoding="utf-8"))
    today = {"topics": [t for t in full["topics"] if "(page:" not in t["name"]]}  # generated names all end "(page: <path>)"
    out = build(DATA, today)
    with open(os.path.join(CODE, "topics.json"), "w", encoding="utf-8") as f:
        json.dump(out, f, indent=1, ensure_ascii=False)
        f.write("\n")
    print(f"topics.json: {len(today['topics'])} entries from topics.json, {len(out['topics']) - len(today['topics'])} new")


if __name__ == "__main__":
    main()
