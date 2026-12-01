#!/usr/bin/env python3
"""Route a Jev question to the source sections to read, and how deeply.

  python3 scripts/route.py "can I put 30 passages in one call?"
  ... --json   machine-readable

Ranks sections with BM25 over the section index, after expanding the question with
synonyms.json. Reference and pattern pages rank above cookbook examples; SDK pages rank
last unless the question is about code. At most 2 sections per file, 6 in all. Each gets
a depth: READ FULL (the question limits a design, or the section is small) or EXTRACT.
Definitions of any primitive named in the question are added as READ FULL.
When the semantic index is on (semantic.py), the keyword list stays as it is and up to SEM_ADD
sections that match by meaning are appended; JEV_SEMANTIC=off, or a missing model or index,
leaves the keyword list alone.
"""
import json, math, os, re, sys
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from paths import CODE as CODE_DIR, DATA, SCRIPTS, REFRESH
import usage_log
import applicability
import setups
try:
    import semantic
except ImportError:  # numpy missing: BM25 alone
    semantic = None
ROOT = DATA
CONSTRAINT = re.compile(r"\b(must|require[sd]?|only|can'?t|cannot|one call|per request|per call|limit|allowed|wrong|correct|need to|have to)\b", re.I)
CODE = re.compile(r"\b(sdk|python|javascript|typescript|client|method|install|import|async|http|api)\b", re.I)
FULL_UNDER = 2500
BOOST = {"reference": 1.35, "pattern": 1.3, "example": 1.0, "vendor": 0.9, "other": 0.6, "sdk": 0.35}
DEFS = {"noul": "docs/primitives__noul.md", "choice": "docs/primitives__choice.md",
        "score": "docs/primitives__score.md", "state": "docs/concepts__state.md",
        "confidence": "docs/confidence.md"}
CONTEXT_WEIGHT = 0.5  # a parent-heading word counts half of one the section says itself, whatever its length
SEM_ADD, SEM_FLOOR = 2, 0.35  # sections appended by meaning; least similarity to append one
STOP = set("a an the of to in on for is are be it i we you can do does how what should with and or this that my our".split())


# A name like TypeSafe is camel-case, so IDENT matches it: a question that names the company reads as SDK-shaped
# and weighs SDK sections in full.
IDENT = re.compile(r"\b(?:[a-z]+_[a-z0-9_]+|[A-Z][a-z]+[A-Z]\w*|[a-z]+[A-Z]\w*)\b")
SDKQ = re.compile(r"\b(sdk|python|client|method|class|constructor|parameter|argument|attribute|exception)s?\b", re.I)


def sdk_shaped(q):
    return bool(IDENT.search(q) or SDKQ.search(q))


def is_code(q):
    return bool(CODE.search(q))


def sdk_weight(q):
    """Weight of an SDK section: full when the question is about code, else BOOST['sdk']."""
    return 1.0 if is_code(q) or sdk_shaped(q) else BOOST["sdk"]


def parts(t):
    return [p.lower() for p in re.findall(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|[0-9]+", t)]


class Toks(list):
    """Index tokens of one section. n is its length for BM25 normalisation: the words as written, without
    the identifier parts (second spellings of words already there). inherited holds the words of the parent
    headings that the section does not say itself (the path flag); they are not part of the section's text."""
    n = 0
    inherited = ()


def toks(s):
    out = Toks()  # identifiers are also indexed as their parts (camelCase, snake_case, escaped \\_)
    n = 0
    for t in re.findall(r"[A-Za-z0-9][A-Za-z0-9_\-/]*", s.replace("\\_", "_")):
        p = parts(t)
        words = [x for x in re.findall(r"[a-z0-9][a-z0-9\-/]*", t.lower()) if x not in STOP]
        out += words
        n += len(words)
        if len(p) > 1:
            out += [x for x in p if x not in STOP]
    out.n = n
    return out


def load():
    try:
        rows = [json.loads(l) for l in open(os.path.join(ROOT, "sections.jsonl"))]
    except FileNotFoundError:
        sys.exit(f"no section found: the library index is missing; run {REFRESH}")
    texts = {}
    if not rows:
        sys.exit(f"no section found: the library index is empty; run {REFRESH}")
    keep, missing, chain = [], set(), {}
    for r in rows:
        try:
            lines = open(os.path.join(ROOT, r["path"]), encoding="utf-8").read().split("\n")
        except FileNotFoundError:
            missing.add(r["path"]); continue
        keep.append(r)
        body = "\n".join(lines[r["line_start"] - 1:r["line_end"]])
        texts[r["id"]] = toks(r["heading"] + " " + r["heading"] + " " + body)  # heading counts double
        c = [h for h in chain.get(r["path"], []) if h[0] < r["level"]]  # parent headings join the keyword text
        chain[r["path"]] = c + [(r["level"], r["heading"])]
        if c:  # only words the section lacks: a word it already says is not said again by its parent
            own = set(texts[r["id"]])
            texts[r["id"]].inherited = [w for w in dict.fromkeys(toks(" ".join(h for _, h in c))) if w not in own]
    for p in sorted(missing):
        print(f"missing source {p}; run {REFRESH}", file=sys.stderr)
    return keep, texts


def expand(q):
    syn = json.load(open(os.path.join(CODE_DIR, "synonyms.json")))
    base = toks(q)
    extra = []
    for t in base:
        for k in (t, t.rstrip("s")):
            for x in syn.get(k, []):
                extra += toks(x)
    return base, extra


def bm25(rows, texts, base, extra, k1=1.4, b=0.75):
    N = len(rows)
    df = Counter(t for r in rows for t in set(texts[r["id"]]) | set(texts[r["id"]].inherited))
    length = {r["id"]: texts[r["id"]].n for r in rows}
    avg = sum(length.values()) / N
    q = Counter(base) + Counter({t: 0.4 for t in extra})  # synonyms count less than the user's words
    out = {}
    for r in rows:
        tf = Counter(texts[r["id"]]); dl = length[r["id"]]; s = 0.0
        for t, w in q.items():
            if tf[t]:
                idf = math.log(1 + (N - df[t] + 0.5) / (df[t] + 0.5))
                s += w * idf * tf[t] * (k1 + 1) / (tf[t] + k1 * (1 - b + b * dl / avg))
            elif t in texts[r["id"]].inherited:
                s += w * math.log(1 + (N - df[t] + 0.5) / (df[t] + 0.5)) * CONTEXT_WEIGHT
        out[r["id"]] = s
    return out



def _page_family(path):
    """docs/api.md, docs/api__errors.md and docs/api__system-one.md share the family docs/api."""
    return path[:-3].split("__")[0] if path.endswith(".md") else path


def topic_section(rows, ref):
    """The row a topic's path#heading names. When TypeSafe moved the page, the one section with that heading in the
    same page family stands in; two or more such sections, or none, give None (the test lists it)."""
    path, head = ref.split("#", 1)
    exact = next((x for x in rows if x["path"] == path and x["heading"] == head), None)
    if exact:
        return exact
    fam = [x for x in rows if x["heading"] == head and _page_family(x["path"]) == _page_family(path)]
    return fam[0] if len(fam) == 1 else None


def route(q, model=None, limit=10, per_page=2, trace=False):
    """limit caps the keyword-and-topic sections (10 today) and per_page the sections a page may add (2 today);
    map mode widens both. The defaults are the routing every other caller gets. trace=True adds a "trace" key, one
    entry per library section saying how far it got (trace_entries); nothing else in the result changes."""
    setups.active()  # a setup name outside setups.KNOWN stops here, before any routing
    model = model or applicability.find_model(q)
    rows, texts = load()
    base, extra = expand(q)
    scores = bm25(rows, texts, base, extra)
    if os.environ.get("JEV_SEMANTIC") == "off":
        sem, sem_why = None, "off: JEV_SEMANTIC=off"
    elif semantic is None:
        sem, sem_why = None, "off: numpy unavailable"
    else:
        sem, why = semantic.scores(q, rows)
        sem_why = "on" if sem else f"off: {why}"
    if sem and max(scores.values()) == 0:  # no word of the question is in the library: gibberish
        sem, sem_why = None, "off: no keyword match"
    code = is_code(q)
    sdkw = sdk_weight(q)
    def final(r):
        boost = BOOST[r["kind"]] if r["kind"] != "sdk" else sdkw
        return scores[r["id"]] * boost
    ranked = sorted((r for r in rows if scores[r["id"]] > 0), key=final, reverse=True)
    picked, per_file, kw_capped = [], Counter(), set()
    for r in ranked:
        if per_file[r["path"]] < per_page:
            picked.append(r); per_file[r["path"]] += 1
        elif trace:  # reached, but its page already had per_page picks
            kw_capped.add(r["id"])
        if len(picked) == max(1, limit - 4):
            break
    # topic map first: the best-scoring section of each mapped page (fix-catalog seeds)
    try:
        topics = json.load(open(os.path.join(CODE_DIR, "topics.json")))["topics"]
    except (json.JSONDecodeError, KeyError) as e:
        sys.exit(f"topics.json is malformed ({e}); fix it before routing (refresh does not rebuild it)")
    by_name = {t["name"]: t for t in topics}
    for t in topics:  # a topic may share another topic's regex ("match_of": its name)
        src = by_name[t["match_of"]] if "match_of" in t else t
        t.setdefault("match", src["match"] if "match" in src else "(?!)")
        t.setdefault("density", src.get("density", t["match"]))
    hit = [t for t in topics if re.search(r"\b(?:" + t["match"] + ")", q, re.I)]
    mapped = []
    for t in hit:
        for p in t["paths"]:
            if "#" in p:  # a named section: path#heading
                r = topic_section(rows, p)
                if r and r["id"] not in {m["id"] for m in mapped}:
                    mapped.append(r)
                continue
            if p in {r["path"] for r in mapped}:
                continue
            cands = sorted((r for r in rows if r["path"] == p), key=lambda r: (-scores[r["id"]], r["line_start"]))
            if t.get("top"):  # a long unheaded page (a blog capture): the sections densest in the topic's own words
                rx = re.compile(r"\b(?:" + t["density"] + ")", re.I)
                dens = {r["id"]: len(rx.findall(" ".join(texts[r["id"]]))) for r in cands}
                cands = sorted(cands, key=lambda r: (-dens[r["id"]], -scores[r["id"]], r["line_start"]))
                cands = [r for r in cands if dens[r["id"]] > 0]
            for r in cands[:t.get("top", 1)]:
                if r["id"] not in {m["id"] for m in mapped}:
                    mapped.append(r)
    kw_ids = [r["id"] for r in picked]
    picked = mapped + [r for r in picked if r["id"] not in {m["id"] for m in mapped}][:max(0, limit - 2 - len(mapped))]
    picked = picked[:limit]
    if sem:  # meaning complements the keyword list: append only, never reorder or drop
        have, per_file = {r["id"] for r in picked}, Counter(r["path"] for r in picked)
        added, sem_blocked = [], {}
        for r in sorted(rows, key=lambda r: (-sem[r["id"]], r["id"])):
            if len(added) == SEM_ADD or sem[r["id"]] < SEM_FLOOR:
                break
            if r["id"] not in have and per_file[r["path"]] < per_page and (r["kind"] != "sdk" or code):
                added.append(r); per_file[r["path"]] += 1
            elif trace and r["id"] not in have:  # reached, but blocked: the page limit first, then the SDK code-word rule
                sem_blocked[r["id"]] = "meaning_page_cap" if per_file[r["path"]] >= per_page else "meaning_sdk_rule"
        picked += added
    n_keyword = len(picked) - (len(added) if sem else 0)
    constraint = bool(CONSTRAINT.search(q))
    secs = [dict(id=r["id"], path=r["path"], heading=r["heading"], kind=r["kind"], tokens=r["tokens"],
                 depth="READ FULL" if constraint or (k < n_keyword and r["tokens"] < FULL_UNDER) else "EXTRACT",
                 by="keyword" if k < n_keyword else "meaning")
            for k, r in enumerate(picked)]  # a section matched only by meaning is a pointer, not a mandatory read
    named = {p for w, p in DEFS.items() if re.search(rf"\b{w}s?\b", q, re.I)}
    defs = []
    for p in sorted(named):
        r = next((x for x in rows if x["path"] == p), None)
        if not r or r["id"] in {x["id"] for x in secs[:n_keyword]}:
            continue
        defs.append(dict(id=r["id"], path=p, heading=r["heading"], kind=r["kind"], tokens=r["tokens"], depth="READ FULL", by="keyword"))
    secs = [x for k, x in enumerate(secs) if k < n_keyword or x["id"] not in {d["id"] for d in defs}]
    ident = {}  # the identifier step: section id -> what it did to it (trace only)
    got = {x["id"] for x in secs + defs}
    chosen, cands = ident_lookup(q, rows)
    ident.update({r["id"]: "outranked" for r in cands})
    for r in chosen:
        if r["id"] not in got:
            defs.append(dict(id=r["id"], path=r["path"], heading=r["heading"], kind=r["kind"], tokens=r["tokens"],
                             depth="READ FULL", by="identifier"))
            ident[r["id"]] = "picked"
        else:
            ident[r["id"]] = "listed"
            for x in secs:
                if x["id"] == r["id"] and x["depth"] != "READ FULL":
                    x["depth"] = "READ FULL"
                    ident[r["id"]] = "raised"
    for x in secs + defs:  # which model a section needs, and whether TypeSafe calls it not production-ready
        a = applicability.lookup(x["path"], x["heading"])
        base = model or applicability.aliases()["jev-latest"]  # NEEDS marks a model newer than the one in use (jev-latest when none is named)
        x["needs"], x["status"], x["note"] = (a["needs"] if not applicability.allowed(a, base) else None), a["status"], a["note"]
    if model:  # a section the model can't run is still listed, after every section that applies
        secs = sorted(secs, key=lambda x: not applicability.allowed(x, model))
        defs = sorted(defs, key=lambda x: not applicability.allowed(x, model))
    out = {"question": q, "model": model, "topics": [t["name"] for t in hit], "constraint": constraint, "sections": secs, "definitions": defs,
           "semantic": sem_why, "n_keyword": n_keyword}
    if trace:
        out["trace"] = trace_entries(rows, final, ranked, kw_ids, kw_capped, mapped, picked[:n_keyword], sem,
                                     [r["id"] for r in added] if sem else [], sem_blocked if sem else {}, secs, defs, ident)
    return out


# ---- the identifier step: a direct lookup for code names ----
SYM_PREFIX = re.compile(r"^(Class|Interface|Variable|Function|Type Alias|Enumeration):\s*", re.I)
SYM_STRUCT = {"returns", "parameters", "inherited from", "properties", "type parameters", "constructors", "constructor",
              "methods", "extends", "overrides", "throws", "example", "call signature", "param", "extended by", "features",
              "bug fixes", "documentation", "index", "type declaration", "accessors", "get signature", "set signature",
              "implementation of", "implements", "remarks", "see", "default value", "defined in", "deprecated", "examples",
              "signature", "overloads", "usage", "chores", "quickstart", "api reference", "installation"}
QTOK = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*")


def symbol(heading):
    """The bare symbol a heading names (Class: Foo, foo(), a.b.foo, log\\_level), or None for a prose or structural heading."""
    h = SYM_PREFIX.sub("", heading.replace("\\", "").replace("`", "")).strip()
    h = re.sub(r"<.*>$", "", h).rstrip("?").replace("()", "")
    if h.lower() in SYM_STRUCT or not h or " " in h or not re.match(r"^[A-Za-z_][A-Za-z0-9_.]*$", h):
        return None
    return h.split(".")[-1]


def symkey(s):
    """One key for a Python and a JavaScript spelling of the same name: log_level and logLevel both give loglevel."""
    return s.replace("_", "").lower()


def sdk_lang(r):
    return "python" if "sdk__python" in r["path"] else "javascript" if "sdk__javascript" in r["path"] else None


def symbol_index(rows):
    """(symkey -> SDK sections whose heading names that symbol, in index order; id -> owner symbols: the symbols of its
    parent headings and its page name)."""
    sym, owners, chain = {}, {}, {}
    for r in rows:
        c = [h for h in chain.get(r["path"], []) if h[0] < r["level"]]
        chain[r["path"]] = c + [(r["level"], r["heading"])]
        o = {symkey(s) for s in (symbol(h) for _, h in c) if s}
        o.add(symkey(os.path.basename(r["path"])[:-3].split("__")[-1]))
        owners[r["id"]] = o
        if r["kind"] == "sdk":
            s = symbol(r["heading"])
            if s:
                sym.setdefault(symkey(s), []).append(r)
    return sym, owners


def ident_lookup(q, rows, add=2):
    """A question word shaped like an identifier (snake_case, camelCase, dotted, or in backticks) whose last
    part is an SDK heading's symbol picks that section; a plain word never does. Among same-named sections: the one whose
    owner the question also names, then the SDK the question names; up to `add` tied best. Returns (chosen, every
    candidate of a matched word), chosen in order and without repeats."""
    sym, owners = symbol_index(rows)
    words = QTOK.findall(q.replace("`", " "))
    back = set(re.findall(r"`([^`]+)`", q))
    names = {symkey(p) for t in words for p in t.split(".")}
    ql = q.lower()
    want = "python" if re.search(r"\bpython\b", ql) else "javascript" if re.search(r"\b(javascript|typescript|node|js|ts)\b", ql) else None
    out, cands = [], []
    for t in words:
        if not (IDENT.search(t) or "." in t or t in back or "_" in t):
            continue
        p = t.split(".")[-1]
        found = sym.get(symkey(p), [])
        if not found:
            continue
        cands += found
        def key(r):
            return (-len(owners[r["id"]] & (names - {symkey(p)})), 0 if want and sdk_lang(r) == want else 1 if not want else 2, r["id"])
        ranked = sorted(found, key=key)
        best = key(ranked[0])[:2]
        tied = [r for r in ranked if key(r)[:2] == best]
        out += [r for r in tied[:add] if r["id"] not in {x["id"] for x in out}]
    return out, cands


def fuse(rows, ranked, sem, code, head, places, per_page):
    """Trial setup "fused": the keyword places after the topic sections (`places`, as many as today's keyword picks
    keep) and, when meaning matching runs, SEM_ADD meaning places, filled from one list instead of keyword picks plus
    appended meaning picks. A section's fused score is 1/(FUSE_K + keyword rank) + 1/(FUSE_K + meaning rank), the two
    ranks the trace records. The candidates are every section outside the list's topic sections (head) with a keyword
    score, and those meaning alone reaches as today: similarity at least SEM_FLOOR, and an SDK section only when the
    question has a code word (without one, an SDK section's meaning rank adds nothing). At most per_page fused picks a
    page. A topic section cut by the list's limit (topic_limit) stays a candidate, as today's meaning picks may append
    one; it is cut only when the topic sections fill the list, so it can take only a meaning place, as today.
    Returns (head plus the keyword places, the meaning places, what the trace needs)."""
    kw_rank = {r["id"]: k + 1 for k, r in enumerate(ranked)}
    sem_rank = {r["id"]: k + 1 for k, r in enumerate(sorted(rows, key=lambda r: (-sem[r["id"]], r["id"])))} if sem else {}
    skip = {r["id"] for r in head}

    def by_meaning(r):  # the SDK code-word rule, as today's meaning picks apply it
        return bool(sem) and (r["kind"] != "sdk" or code)

    def score(r):
        s = 1 / (FUSE_K + kw_rank[r["id"]]) if r["id"] in kw_rank else 0.0
        return s + (1 / (FUSE_K + sem_rank[r["id"]]) if by_meaning(r) else 0.0)
    cands = [r for r in rows if r["id"] not in skip
             and (r["id"] in kw_rank or (by_meaning(r) and sem[r["id"]] >= SEM_FLOOR))]
    inf = float("inf")
    order = sorted(cands, key=lambda r: (-score(r), kw_rank.get(r["id"], inf), sem_rank.get(r["id"], inf), r["id"]))
    total = places + (SEM_ADD if sem else 0)
    chosen, per_file, capped = [], Counter(), set()
    for r in order:
        if len(chosen) == total:
            break
        if per_file[r["path"]] < per_page:
            chosen.append(r); per_file[r["path"]] += 1
        else:  # reached, but its page already had per_page fused picks
            capped.add(r["id"])
    info = {"rank": {r["id"]: k + 1 for k, r in enumerate(order)}, "capped": capped,
            "sdk_rule": {r["id"] for r in rows if sem and r["kind"] == "sdk" and not code}}
    return head + chosen[:places], chosen[places:], info


def trace_entries(rows, final, ranked, kw_ids, kw_capped, mapped, keyword_list, sem, added, sem_blocked, secs, defs, ident=None):
    """One entry per library section, in index order: how far it got in each branch of one route call.
    kw_score is the score the keyword ranking sorts by (BM25 times the kind's weight); kw_rank its 1-based place among
    sections scoring above 0. kw_loss: picked (in the keyword-and-topic list, or added as a definition), topic_limit
    (named by a matched topic, cut because the topic sections alone passed the list's limit), topic_fill
    (one of the keyword picks, cut when topic sections filled the list), keyword_page_cap (reached by the keyword
    picks but its page already had its share), keyword_cut (ranked, never reached), no_keyword_score.
    similarity and meaning_rank (1-based over every section, by similarity) are null when meaning matching did not run.
    meaning_loss: picked (appended by meaning), meaning_page_cap or meaning_sdk_rule (reached by meaning matching but
    blocked), meaning_floor (outside its additions or under SEM_FLOOR); null when the keyword list already held the
    section (meaning matching runs only over the rest) or meaning matching did not run. topic_hit: a matched topic
    named the section, whether or not it stayed in the list. depth: as printed (READ FULL or EXTRACT), null if not.
    identifier, the step after the definitions: picked (added in full, by: identifier), raised (listed as EXTRACT, raised
    to READ FULL), listed (already listed in full), outranked (a same-named candidate the lookup did not choose), null
    when no identifier word named it. A section this step adds keeps the kw_loss and meaning_loss the earlier steps gave it."""
    kw_rank = {r["id"]: k + 1 for k, r in enumerate(ranked)}
    kw_set, mapped_ids, listed = set(kw_ids), {r["id"] for r in mapped}, {r["id"] for r in keyword_list}
    def_ids = {d["id"] for d in defs if d.get("by") != "identifier"}
    sem_rank = {r["id"]: k + 1 for k, r in enumerate(sorted(rows, key=lambda r: (-sem[r["id"]], r["id"])))} if sem else {}
    depth = {s["id"]: s["depth"] for s in secs}
    depth.update({d["id"]: "READ FULL" for d in defs})
    added = set(added)
    out = []
    for r in rows:
        i = r["id"]
        if i in listed or i in def_ids:
            kw_loss = "picked"
        elif i in mapped_ids:
            kw_loss = "topic_limit"
        elif i in kw_set:
            kw_loss = "topic_fill"
        elif i in kw_capped:
            kw_loss = "keyword_page_cap"
        elif i in kw_rank:
            kw_loss = "keyword_cut"
        else:
            kw_loss = "no_keyword_score"
        if not sem or i in listed:
            meaning_loss = None
        elif i in added:
            meaning_loss = "picked"
        else:
            meaning_loss = sem_blocked.get(i, "meaning_floor")
        out.append({"id": i, "kw_score": final(r), "kw_rank": kw_rank.get(i), "kw_loss": kw_loss,
                    "similarity": sem[i] if sem else None, "meaning_rank": sem_rank.get(i), "meaning_loss": meaning_loss,
                    "topic_hit": i in mapped_ids, "depth": depth.get(i)})
        out[-1]["identifier"] = (ident or {}).get(i)
    return out


USAGE = 'usage: route.py [--json] [--model <jev-model>] "<question>"'


def main():
    args, model = [a for a in sys.argv[1:] if a != "--json"], None
    if "--model" in args:
        i = args.index("--model")
        model = args[i + 1] if i + 1 < len(args) and not args[i + 1].startswith("--") else None
        args = args[:i] + args[i + (2 if model else 1):]
        if model is None:
            print("warning: --model needs a value such as jev-1.13.0; routing with no model", file=sys.stderr)
        else:
            model = applicability.checked(model)
    if not args:
        sys.exit(USAGE)
    if args in (["-h"], ["--help"]):  # a help flag alone is never a question, so it is not routed or logged
        print(USAGE); return
    res = route(" ".join(args), model=model)
    usage_log.write("route", question=res["question"], constraint=res["constraint"], topics=res["topics"], semantic=res["semantic"], cwd=os.getcwd(),
                    sections=[{"id": s["id"], "depth": s["depth"], "kind": s["kind"], "by": s["by"]}
                              for s in res["sections"]],
                    definitions=[{"id": d["id"], "depth": d["depth"], "kind": d["kind"]} for d in res["definitions"]])
    if "refresh.sh" in res["semantic"] or "unavailable" in res["semantic"]:  # something to fix
        print(f"semantic routing {res['semantic']}", file=sys.stderr)
    if "--json" in sys.argv:
        print(json.dumps(res, indent=1)); return
    if not res["sections"] and not res["definitions"]:
        print(f"no section found; refresh the library ({REFRESH}) or read the indexes")
        print(semantic_line(res)); return
    label = {"reference": "reference rule", "pattern": "pattern", "example": "cookbook example", "sdk": "sdk reference", "vendor": "vendor claim", "other": "other"}
    print(f"Question: {res['question']}" + ("  [limits a design: read in full]" if res["constraint"] else ""))
    if res["topics"]:
        print("Topics matched: " + "; ".join(res["topics"]))
    items = res["sections"] + res["definitions"]
    if res["model"]:  # sections the model can't run come last, after the definitions too
        items = sorted(items, key=lambda x: not applicability.allowed(x, res["model"]))
        print(f"Model: {res['model']}")
    for s in items:
        print(f"{s['depth']:9} | {label[s['kind']]:16} | {s['path']}#{s['heading']} | {s['tokens']} tok{marks(s)}\n"
              f"          python3 {SCRIPTS}/read.py '{s['id']}'")
    print("READ FULL items: read every one with read.py before any claim. EXTRACT items: claims from them are unverified until read in full.")
    print(semantic_line(res))


def marks(s):
    out = f" | NEEDS {s['needs']}" if s.get("needs") else ""
    if s.get("status") == "experimental":
        out += " | EXPERIMENTAL: " + (s.get("note") or "TypeSafe says not production-ready")
    elif s.get("status") == "part-experimental":
        out += " | PART EXPERIMENTAL: " + (s.get("note") or "TypeSafe says image support is not production-ready")
    return out


def semantic_line(res):
    return "semantic: on" if res["semantic"] == "on" else f"semantic: off ({res['semantic'][5:]})"


if __name__ == "__main__":
    main()
