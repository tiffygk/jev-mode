#!/usr/bin/env python3
"""One call for a Jev question: route it (in your words, and in the docs' words when given), read every READ FULL
section in reading order up to the bundle cap, and print one bundle with a citation line per section. Sections past the
cap are never dropped: up to a third of the cap, they are listed with their read.py commands for this session to read;
past that, they go to readers in a reading plan, so this session takes in at most about 1.33 times the cap.
  jev.py "<question>" [--docs-words "<question in the docs' words>"] [--model jev-1.13.0] [--cap 24000] [--json]
  jev.py "<q1>" --also "<q2>" [--also ...]   several questions, one shared cap, a COVERAGE block (at most 8 questions)
  jev.py --map "<goal>"                        an outline of the pages and sections that may answer a broad goal; reads nothing"""
import argparse, datetime, hashlib, json, os, shlex, sys, tempfile, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import route as R
import read as RD
import usage_log
import applicability
import paths
from paths import CODE, REFRESH
import clean
import setups
import jev_client
import rerank

CAP = 24000         # the bundle cap: page text printed at once


def direct_limit(cap):
    """Tokens left past the bundle cap that this session reads itself; more than this go to readers."""
    return cap // 3
ORDER = {"reference": 0, "pattern": 1, "sdk": 2, "example": 3, "vendor": 4, "other": 5}
MAX_QUESTIONS = 8   # sub-questions in one call
MAX_BATCHES = 6     # reading-plan batches; past that the goal is too broad
MAP_TOKENS = 1500   # outline size, counted as characters / 4
LABEL = {"reference": "reference rule", "pattern": "pattern", "example": "cookbook example", "sdk": "sdk reference",
         "vendor": "vendor claim", "other": "other"}
SCOPE = ("SCOPE: use these sections for what this turn asks or builds; for a part not covered here, "
         "run jev.py when that part starts.")
NEXT = 'Next: run jev.py with one question per topic you need: jev.py "<q1>" --also "<q2>" ...'


def reading_plan(not_read, cap):
    """Batches of unread sections in reading order; each fits the cap, and a section over the cap stands alone.
    A page whose unread sections fit under the cap together moves as one unit, placed where its first section is."""
    pages = {}
    for s in not_read:
        pages.setdefault(s.get("path", s["id"]), []).append(s)
    units, placed = [], set()
    for s in not_read:
        page = s.get("path", s["id"])
        group = pages[page]
        if len(group) > 1 and sum(g["tokens"] for g in group) <= cap:
            if page not in placed:
                placed.add(page)
                units.append(group)
        else:
            units.append([s])
    batches, cur, used = [], [], 0
    for unit in units:
        t = sum(s["tokens"] for s in unit)
        if cur and used + t > cap:
            batches.append(cur)
            cur, used = [], 0
        cur += unit
        used += t
    if cur:
        batches.append(cur)
    return batches


def save_plan(qs, batches):
    """Write <data>/plans/<plan_id>.json (folder owner-only, file written atomically) and return the plan id. The file is
    what check_findings.py reads, so JEV_LOG=off does not stop it."""
    created = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    plan_id = "p" + hashlib.sha256((json.dumps(qs) + created + str(os.getpid())).encode()).hexdigest()[:8]
    d = os.path.join(paths.DATA, "plans")
    paths.private_dirs(d)  # every folder it creates is owner-only; one made earlier with looser permissions is tightened
    plan = {"plan_id": plan_id, "created": created, "goal": list(qs),
            "batches": [{"n": n, "ids": [s["id"] for s in b], "tokens": sum(s["tokens"] for s in b)} for n, b in enumerate(batches, 1)]}
    fd, tmp = tempfile.mkstemp(dir=d, prefix=".tmp-", suffix=".json")  # mkstemp makes the file 0600
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(plan, f, indent=1)
        os.replace(tmp, os.path.join(d, plan_id + ".json"))
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    return plan_id


READER_SOURCES = ("JEV-SOURCES: your reading for this goal is the read.py commands below, already routed; run them and "
                  "no other search (no jev.py or route.py), and quote only from those sections.")
# The reader brief carries the JEV-SOURCES marker the dispatch hook looks for, but not SKILL.md's routing line: a reader
# told to run jev.py routes its own goal again and reads far past its batch (a live test, 2026-10-19).


def reader_block(plan_id, n, batch, qs):
    rd = f"python3 {os.path.join(CODE, 'scripts', 'read.py')}"
    return "\n".join([
        f"----- READER BRIEF plan {plan_id} batch {n} -----",
        f"JEV-READER: plan {plan_id} batch {n}",
        READER_SOURCES,
        "GOAL: " + " | ".join(qs),
        "Read these sections in full, in order:",
        *[f"  {rd} {shlex.quote(s['id'])}   # {s['path']}#{s['heading']}" for s in batch],
        "Return only lines of this form, at most 12, with no page text:",
        'FINDING: <one sentence> | CITE AS: <path#heading (label)> | QUOTE: "<exact words>"',
        "Start your reply with the JEV-READER line above.",
        "----- END READER BRIEF -----"])


# --- v3 back end (prototype 1): rerank scores the wide list, rerank-narrow today's list ---------------------------
SLOT = {"rerank": "rerank", "rerank-narrow": "rerank_narrow"}  # each part's needed cutoff


def arm():
    """The back end the switches turn on: rerank when its switch is on, else rerank-narrow, else None."""
    on = setups.active()
    return next((p for p in ("rerank", "rerank-narrow") if p in on), None)


def _merge(results):
    """(candidates by id in routing order, forced ids): definitions, identifier picks and topic-map picks
    (route's topic_pick) are forced picks, which no part cuts or asks about."""
    cands, forced = {}, set()
    for res in results:
        for d in res["sections"]:
            cands.setdefault(d["id"], d)
            if d.get("topic_pick"):
                forced.add(d["id"])
        for d in res.get("definitions", []):
            cands.setdefault(d["id"], dict(d, depth="READ FULL"))
            forced.add(d["id"])
    return cands, forced


def _free_trim(group, model, log, cut_ids, routes=None):
    """The free trim's sections (forced picks first, then the wide list cut at the free_trim cutoff, best meaning
    score first), or None for today's list: no cutoffs entry, or no meaning scores. It asks Jev nothing. routes, when
    a list, gets each wide route call, as rerank's does."""
    try:
        cut = rerank.load("free-trim")[1]["free_trim"]
    except (OSError, ValueError, KeyError):
        if log:
            usage_log.write("jev_fallback", reason="cutoffs file")
        return None
    results = [R.route(p, model=model, wide=True, trace=True) for p in group]
    if routes is not None:
        routes.extend({"question": p, "semantic": res["semantic"], "trace": res["trace"]}
                      for p, res in zip(group, results))
    cands, forced = _merge(results)
    sem = {}
    for res in results:
        for e in res["trace"]:
            if e.get("similarity") is not None:
                sem[e["id"]] = max(sem.get(e["id"], -1.0), e["similarity"])
    if not sem:  # meaning scores off: nothing to cut by
        if log:
            usage_log.write("jev_fallback", reason="no meaning scores")
        return None
    rest = [s for s in cands.values() if s["id"] not in forced]
    kept = rerank.free_trim(rest, sem, cut)
    if cut_ids is not None:
        keep = {s["id"] for s in kept}
        cut_ids.extend(s["id"] for s in rest if s["id"] not in keep)
    return [s for s in cands.values() if s["id"] in forced] + kept


def _fallback(part, reason=None):
    jev_client.note(None, None, part, False, None, "fallback")
    if reason:
        jev_client.RUN["reason"] = reason
    return None


def retrieval(group, model, today, log=True, routes=None, cut_ids=None):
    """The sections the back end prints, in its order, or None for today's list. group: the question and its
    docs-words phrasing; today: today's route results for them (rerank-narrow's candidates). log=False writes no
    usage-log line; routes, when a list, gets each wide route call rerank scores (question, semantic, trace);
    cut_ids, when a list, gets the ids of the candidates Jev cut, in routing order."""
    back = arm()
    if back is None and setups.on("free-trim"):
        return _free_trim(group, model, log, cut_ids, routes)
    q, dw = group[0], (group[1] if len(group) > 1 else None)
    start = time.monotonic()
    try:
        try:
            cut = rerank.load(back)[1]
        except (OSError, ValueError, KeyError):  # missing, damaged, or no entry for this part
            if log:
                usage_log.write("jev_fallback", reason="cutoffs file")
            return _fallback(back, "cutoffs file")
        if back == "rerank-narrow":
            cands, forced = _merge(today)
        else:
            wide = []
            for p in group:
                res = R.route(p, model=model, wide=True, trace=True) if routes is not None else \
                    R.route(p, model=model, wide=True)
                wide.append(res)
                if routes is not None:
                    routes.append({"question": p, "semantic": res["semantic"], "trace": res["trace"]})
            cands, forced = _merge(wide)
        rest = [s for s in cands.values() if s["id"] not in forced]
        sc = rerank.score(back, q, dw, rest, deadline_s=rerank.DEADLINE_S - (time.monotonic() - start), log=log)
        rids = dict(rerank.LAST["ids"])
        inj = sc.pop("_request", {}).get("injected")
        if inj is not None and inj >= cut["injection"]:  # layer 5: the free router's bundle, no further request
            jev_client.note(None, rids.get("_request"), "injected", False, inj, "fallback")
            jev_client.RUN["reason"] = "injected"
            if log:  # as the bounds fallback below: one line saying why the free bundle printed
                usage_log.write("jev_fallback", reason="injected")
            return None
        # No contradicts cutoff is passed: the frozen question set asks only `needed`, so no contradicts answer exists
        # to read (order() takes one for a set that asks it). The contradicts slot is hashed and copied unread.
        kept, dropped, why = rerank.order(list(cands.values()), sc, cut[SLOT[back]], forced)
    except jev_client.Unavailable as e:  # the client logged the one fallback line
        return _fallback(back, e.reason)
    except (KeyError, OSError, ValueError):  # a library refresh removed or renumbered a section mid-lookup
        if log:
            usage_log.write("jev_fallback", reason="library changed")
        return _fallback(back, "library changed")
    if why:  # layer 2 bounds: the router's order, logged unless the caller turned logging off
        if log:
            usage_log.write("jev_fallback", reason=why)
        return _fallback(back, why)
    if cut_ids is not None:
        cut_ids.extend(s["id"] for s in dropped)
    for s in kept:
        outcome = "forced" if s["id"] in forced else "kept"
        jev_client.note(s["id"], rids.get(s["id"]), "needed", s["id"] not in forced,
                        sc.get(s["id"], {}).get("needed"), outcome)
    for s in dropped:
        jev_client.note(s["id"], rids.get(s["id"]), "needed", True, sc.get(s["id"], {}).get("needed"), "cut")
    return kept


def bundle(questions, model=None, cap=CAP, log=True, coverage=True, trace=False):
    """questions: strings, or a list of phrasings of one question (a question and its docs-words phrasing). One cap and one
    dedupe cover them all; coverage says, per question, which READ FULL sections it reached and where each one went.
    trace=True adds "trace": each route call's question, semantic state and route trace, and where the cap put each
    routed section (printed, not_read or extract); nothing else in the result changes.
    With a switch that calls Jev on (setups.JEV), the back end picks and orders the sections (retrieval), and the
    result also gets December's bundle keys, path ("jev" when any Jev answer was used, else "no-jev"), jev_reason (why
    not, else None), jev_input_tokens and jev_unsure (always [] in v3: the back end keeps or cuts each section at its
    cutoff and has no unsure band; the key stays so a runner built for it still reads a list); with trace=True also trace["jev"] (one entry per answer a part
    acted on), trace["jev_calls"] (one record per request) and trace["jev_routes"] (each wide route call rerank
    scored, or the free trim cut by, as in trace["calls"]). When the back end's picks print, coverage is built from what it kept for each
    question, and each coverage entry also has "cut": the candidates Jev cut for that question."""
    jev_on = setups.jev_on()
    if jev_on:
        jev_client.start_run()
    groups = [[q] if isinstance(q, str) else list(q) for q in questions]
    flat = [p for g in groups for p in g]
    seen, sem, reached, full_for = {}, "off", [[] for _ in groups], [set() for _ in groups]
    model = model or applicability.find_model(" ".join(flat))  # found once, from every phrasing; the oldest wins
    used_model = model
    calls, routed, spans = [], [], []
    for gi, g in enumerate(groups):
        spans.append(len(routed))
        for q in g:
            res = R.route(q, model=model, trace=True) if trace else R.route(q, model=model)  # without trace, today's call
            routed.append(res)
            sem = res["semantic"]
            if trace:
                calls.append({"question": q, "semantic": res["semantic"], "trace": res["trace"]})
            if log:
                usage_log.write("route", question=q, model=model, via="jev.py", semantic=res["semantic"],
                                sections=[{"id": s["id"], "depth": s["depth"], "kind": s["kind"], "by": s.get("by")} for s in res["sections"]],
                                definitions=[{"id": d["id"], "depth": "READ FULL", "kind": d["kind"]} for d in res.get("definitions", [])])
            defs = [dict(s, depth="READ FULL") for s in res.get("definitions", [])]  # route.py prints these as READ FULL
            for d in res["sections"] + defs:
                if d["id"] not in reached[gi]:
                    reached[gi].append(d["id"])
                if d["depth"] == "READ FULL":
                    full_for[gi].add(d["id"])  # this question reached it in full
                if d["id"] not in seen or (d["depth"] == "READ FULL" and seen[d["id"]]["depth"] != "READ FULL"):
                    seen[d["id"]] = d  # every routed section arrives READ FULL; the merge keeps one entry per id
    full = [s for s in seen.values() if s["depth"] == "READ FULL"]
    extract = [s for s in seen.values() if s["depth"] != "READ FULL"]  # kept for callers; always empty now
    # a section the model in use is too old for goes after every applicable one, then by kind; with no model, none is demoted
    def too_new(s):
        return bool(s.get("needs_newer")) or (used_model is not None and not applicability.allowed(s, used_model))
    picked, jev_routes, cut_for = None, [], [[] for _ in groups]
    if jev_on or setups.on("free-trim"):
        spans.append(len(routed))
        got = []
        for i, g in enumerate(groups):  # stop at the first fallback: the later questions would be paid for and unused
            got.append(retrieval(g, model, routed[spans[i]:spans[i + 1]], log=log,
                                 routes=jev_routes if trace else None, cut_ids=cut_for[i]))
            if got[-1] is None:
                break
        if all(p is not None for p in got):  # each --also question gets the main question's handling
            picked, ids = [], set()
            for p in got:
                picked += [s for s in p if s["id"] not in ids and not ids.add(s["id"])]
            # coverage follows the back end's picks: what it kept for each question is what that question reached
            reached = [[s["id"] for s in p] for p in got]
            full_for = [{s["id"] for s in p if s.get("depth", "READ FULL") == "READ FULL"} for p in got]
        elif jev_on:  # one fell back: today's list prints, and no answer is used
            for e in jev_client.RUN["jev"]:
                e["outcome"] = "fallback"
    if picked is not None:
        full = sorted(picked, key=too_new)  # the back end's order stands; only a too-new section moves last
    else:
        full.sort(key=lambda s: (too_new(s), ORDER.get(s["kind"], 9)))
    read, read_ids, read_refs, not_read, notices, used = [], [], [], [], [], 0
    for s in full:
        if read and used + s["tokens"] > cap:
            not_read.append(s)
            continue
        first, rest = RD.render(s["id"]).split("\n", 1)
        read.append(first + R.marks(s) + "\n" + rest)  # CITE AS line plus any NEEDS / EXPERIMENTAL label
        read_ids.append(s["id"])
        read_refs.append(f"{s['path']}#{s['heading']}")
        n = clean.code_shaped(rest.split("\n"))
        if n >= 10:
            notices.append(f"NOTICE: {s['path']}#{s['heading']} looks like site code ({n} code-shaped lines). "
                           f"Run {REFRESH} to re-clean; treat this section as unverified until then.")
        if log:
            usage_log.write("read", id=s["id"], extract=False, tokens=s["tokens"], via="jev.py")
        used += s["tokens"]
    plan, too_broad = [], None
    if 3 * sum(s["tokens"] for s in not_read) > cap:  # more than a third of the cap (direct_limit), compared exactly
        plan = reading_plan(not_read, cap)
        if len(plan) > MAX_BATCHES:  # no partial plan: the goal is narrowed or split instead
            too_broad = {"batches": len(plan), "tokens": sum(s["tokens"] for s in not_read)}
            plan = []
    out = {"read": read, "read_ids": read_ids, "read_refs": read_refs, "not_read": not_read, "extract": extract,
           "semantic": sem, "plan": [[s["id"] for s in b] for b in plan], "plan_batches": plan, "notices": notices,
           "too_broad": too_broad}
    if coverage:
        rd, nr = set(read_ids), {s["id"] for s in not_read}
        out["coverage"] = [{"q": g[0], "read": [i for i in ids if i in rd and i in ff], "planned": [i for i in ids if i in nr and i in ff],
                            "extract": [i for i in ids if i not in ff]}
                           for g, ids, ff in zip(groups, reached, full_for)]
        if picked is not None:  # with the back end's picks, each question also lists what Jev cut for it
            for c, cut in zip(out["coverage"], cut_for):
                c["cut"] = list(cut)
    if trace:
        where = {i: "printed" for i in read_ids}
        where.update({s["id"]: "not_read" for s in not_read})
        where.update({s["id"]: "extract" for s in extract})
        out["trace"] = {"calls": calls, "cap": where}
        if jev_on or setups.on("free-trim"):
            out["trace"]["jev_routes"] = jev_routes  # the wide route calls rerank scored or the free trim cut by; none for rerank-narrow
    if jev_on:
        run = jev_client.RUN
        used = any(e["outcome"] != "fallback" for e in run["jev"])
        errors = [c["error"] for c in run["calls"] if c.get("error")]
        out["path"] = "jev" if used else "no-jev"
        out["jev_reason"] = None if used else (run.get("reason") or (errors[0] if errors else "no Jev call"))
        out["jev_input_tokens"] = sum(c["usage"]["input_tokens"] for c in run["calls"])
        out["jev_unsure"] = list(run["unsure"])
        if trace:
            out["trace"].update(jev=list(run["jev"]), jev_calls=list(run["calls"]))
    return out


def map_blocks(secs):
    """map_outline's lines for sections that carry path, kind, heading and tokens: one block per page, in the order the
    pages first appear: the page line (label, section count, size of the listed sections), then one line per heading."""
    pages = {}
    for s in secs:
        pages.setdefault(s["path"], []).append(s)
    blocks = []
    for path, group in pages.items():  # a page's token figure counts only its listed sections, not the whole page
        n = len(group)
        head = f"{path} ({LABEL.get(group[0]['kind'], 'other')}, {n} section{'s' if n != 1 else ''}, ~{sum(x['tokens'] for x in group):,} tokens)"
        blocks.append([head] + [f"  - {x['heading']} (~{x['tokens']:,})" for x in group])
    return blocks


def capped_map_lines(blocks, budget=MAP_TOKENS):
    """The MAP lines of a reading plan, whole pages in order, within the same budget as map_outline (characters / 4).
    Lines past the budget become one closing count."""
    lines = [l for b in blocks for l in b]
    kept, used = [], 0
    for l in lines:
        if (used + len(l) + 1) / 4 > budget:
            break
        kept.append(l)
        used += len(l) + 1
    if len(kept) < len(lines):
        # the closing line counts against the budget too
        while kept and (used + 40) / 4 > budget:
            used -= len(kept.pop()) + 1
        kept.append("MAP: %d more headings not shown" % (len(lines) - len(kept)))
    return kept


def map_outline(goal, docs_words=None, budget=MAP_TOKENS, model=None):
    """The pages and sections that may answer a broad goal: path, label, headings and sizes, no section text, nothing logged.
    Pages come in rank order of each page's best section; pages that do not fit the budget (characters / 4) become a count."""
    phrasings = [goal] + ([docs_words] if docs_words else [])
    model = model or applicability.find_model(" ".join(phrasings))
    ranked = []
    for pi, q in enumerate(phrasings):
        res = R.route(q, model=model, limit=30, per_page=3)
        for rank, s in enumerate(res["sections"] + [dict(d, depth="READ FULL") for d in res.get("definitions", [])]):
            ranked.append((rank, pi, s))
    ranked.sort(key=lambda t: (t[0], t[1]))
    pages, ids = {}, set()
    for _, _, s in ranked:
        if s["id"] not in ids:
            ids.add(s["id"])
            pages.setdefault(s["path"], []).append(s)
    if not pages:
        return f"MAP: {goal[:200]}\nno section found; route in other words or refresh\n"
    blocks = map_blocks([x for secs in pages.values() for x in secs])

    def text(kept):
        lines = [f"MAP: {goal[:200]}"] + [l for b in blocks[:kept] for l in b]
        more = len(blocks) - kept
        if more:
            lines.append(f"... and {more} more page{'s' if more != 1 else ''}")
        return "\n".join(lines + [NEXT]) + "\n"
    kept = 1  # at least one page, whatever the budget
    while kept < len(blocks) and len(text(kept + 1)) / 4 <= budget:
        kept += 1
    return text(kept)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("question", help="the question, or with --map the goal")
    ap.add_argument("--docs-words")
    ap.add_argument("--also", action="append", default=[], help="another question; repeat up to %d in all" % (MAX_QUESTIONS - 1))
    ap.add_argument("--map", action="store_true", help="print an outline of the pages that may answer the goal; read nothing")
    ap.add_argument("--model")
    ap.add_argument("--cap", type=int, default=CAP, help="the bundle cap (default %(default)s); leftovers over a third of it go to readers")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    model = applicability.checked(a.model)
    if a.map and a.also:
        print("--map takes one goal; run --also without --map", file=sys.stderr)
        return 2
    if a.map:
        print(map_outline(a.question, a.docs_words, MAP_TOKENS, model), end="")
        return 0
    if 1 + len(a.also) > MAX_QUESTIONS:
        print(f"too many sub-questions ({1 + len(a.also)}); split the goal into two runs of at most {MAX_QUESTIONS}", file=sys.stderr)
        return 2
    groups = [[a.question] + ([a.docs_words] if a.docs_words else [])] + [[q] for q in a.also]  # docs-words go with the first only
    qs = [p for g in groups for p in g]
    b = bundle(groups, model, a.cap)
    usage_log.write("jev", questions=qs, model=model, cap=a.cap, read=b["read_ids"],
                    not_read=[s["id"] for s in b["not_read"]], extract=[s["id"] for s in b["extract"]])
    plan_id = save_plan(qs, b["plan_batches"]) if b["plan_batches"] else None
    if a.json:
        print(json.dumps({**{k: v for k, v in b.items() if k != "plan_batches"}, **({"plan_id": plan_id} if plan_id else {}), "not_read": [s["id"] for s in b["not_read"]],
                          "extract": [s["id"] for s in b["extract"]]}, indent=1))
        return 0
    print("\n\n".join(b["read"]) or "no section found; route in other words or refresh")
    rd = f"python3 {os.path.join(CODE, 'scripts', 'read.py')}"
    for line in b["notices"]:
        print(line)
    if b["too_broad"]:
        print(f"goal too broad: {b['too_broad']['batches']} batches ({b['too_broad']['tokens']:,} tokens); "
              f"narrow the goal or split it into runs")
    elif b["plan_batches"]:
        total = sum(s["tokens"] for s in b["not_read"])
        print(f"READING PLAN: {len(b['not_read'])} sections, {total:,} tokens not yet read, more than a third of the bundle cap ({a.cap:,}). "
              f"Start one reader per batch. If you can't start subagents, read at most one batch: the sections your task relies on, "
              f"chosen from the MAP. If your task needs more, stop and report which parts to split into separate tasks.")
        print("GOAL: " + " | ".join(qs))
        for n, batch in enumerate(b["plan_batches"], 1):
            print(f"BATCH {n} (~{sum(s['tokens'] for s in batch):,} tokens)")
        print("MAP (for choosing what to read; never state a fact from it):")
        print("\n".join(capped_map_lines(map_blocks(b["not_read"]))))
        for n, batch in enumerate(b["plan_batches"], 1):
            print(reader_block(plan_id, n, batch, qs))
    else:
        for s in b["not_read"]:
            print(f"NOT YET READ (past the bundle cap; read it yourself): {rd} {shlex.quote(s['id'])}  # {s['path']}#{s['heading']}")
    if len(groups) > 1:
        for c in b["coverage"]:
            if not c["read"] and not c["planned"]:
                print(f"NO SOURCE FOUND: {c['q']}")
        print("COVERAGE:")
        for n, c in enumerate(b["coverage"], 1):
            if not c["read"] and not c["planned"]:
                print(f"  {n}. {c['q']}: NO SOURCE FOUND (nothing to read in full)")
            else:
                word = "unread" if b["too_broad"] else "in plan"  # a too-broad goal has no plan to be in
                print(f"  {n}. {c['q']}: read {len(c['read'])}, {word} {len(c['planned'])}")
    print(f"semantic: {b['semantic']}")
    if len(groups) > 1:
        print(SCOPE)
    return 0


if __name__ == "__main__":
    sys.exit(main())
