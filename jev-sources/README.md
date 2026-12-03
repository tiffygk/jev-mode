# Jev Sources

Hate when your coding harness hallucinates Jev functionality or implements Jev from memory? Want to avoid a research agent getting called every session? Jev Sources (updated for 1.14) matches your question by keywords and meaning. Only the most relevant TypeSafe documentation sections land in your coding harness's context.

It answers Jev questions from TypeSafe's official docs, cookbooks, patterns and blog posts. It never calls Jev: your coding agent's Claude or Codex model does the reading, so no TypeSafe key is needed. On 109 requests never used in tuning, it handed over 81% of the facts each needed, on average.

## Sample

> **jev.py** on "can I put 30 passages in one call?", trimmed
> ### How many questions you can ask
>
> - `CITE AS: docs/primitives.md#How many questions you can ask (reference rule)` "There is no limit on the number of questions in a request."
> - `CITE AS: cookbooks/parallel_questions.md#Parallel questions (cookbook example)`

## Labels

Each section `jev.py` finds gets a label:

| Label | The model | Set when |
|---|---|---|
| **Kind** | Cites it beside each fact | Every section: reference rule, pattern, cookbook example, SDK reference, vendor claim, or other (demo and legal pages) |
| **READ&nbsp;FULL** | Reads it all before any claim | Every section `jev.py` lists, however long |
| **NEEDS** | Names the model it needs; reads it last if you named an older one | The page needs a newer model than you named (or jev-latest), per TypeSafe's limits |
| **EXPERIMENTAL** | Quotes TypeSafe's line that it isn't production-ready | TypeSafe calls it experimental, or PART EXPERIMENTAL when only part is |

## How it works

<picture>
  <source media="(max-width: 600px) and (prefers-color-scheme: dark)" srcset="images/how-it-works-narrow-dark.svg">
  <source media="(max-width: 600px)" srcset="images/how-it-works-narrow.svg">
  <source media="(prefers-color-scheme: dark)" srcset="images/how-it-works-dark.svg">
  <img alt="Diagram showing how one Jev question moves from the reminder hook through question writing, keyword retrieval, the topic map, semantic retrieval, name lookup, labels and full reads to an answer with citations and an answer check." src="images/how-it-works.svg">
</picture>

1. A hook sees a Jev word in your message (the skill's name counts) and tells the model to run `jev.py`. Otherwise, `jev.py` runs only if the model loads the skill itself.
2. The model turns your message into questions, one per part of a build, and repeats the first in the docs' wording.
3. `jev.py` routes each question, then reads the best matches:
   - Keywords score every section and boost reference rules and patterns; a name like `request_id` also matches its parts.
   - A topic map covering every library page puts the sections a matching topic names first.
   - A small offline model adds up to two sections per question wording that match by meaning.
   - The word Noul, Choice, Score, State or Confidence adds the start of its page. An SDK function or setting name adds up to two SDK sections.
   - `jev.py` reads every listed section in full, reference rules first, up to a 24,000-token cap. The model reads the remaining sections if they total a third of the cap or less; otherwise subagents do, or `jev.py` asks you to narrow a too-broad goal. A build names any part that found nothing.
4. The model answers in its own words, citing each section and label, or says "the docs don't say". When the answer ends, a hook sends back misquotes and citations to missing sections, once.

Logs stay on your machine. `JEV_LOG=off` stops the usage logs in `~/.claude/jev-sources-data/logs/`; hooks' text logs in `~/.claude/hooks/` and saved reading plans are still kept.

## How it stays current

With the hooks installed, your first Jev message after two days starts a background check for new or re-dated TypeSafe pages. A later message names any changes. If no check finishes in seven days, the model tells you to run the refresh command. Without the hooks, run `refresh.sh --fetch` yourself.

Each check flags a broken page or an index that doesn't match the saved pages. After a page changes, the check reruns the routing tests and lists the citations affected. With pytest installed, it runs the library tests; `JEV_LIBRARY_TESTS=off` skips them.

## What it reads

It reads TypeSafe's docs (including Models and the API and SDK reference), patterns, cookbooks and blog posts (labeled vendor claims). `SOURCES.md` in the data folder lists every page your copy holds and when it was saved. It covers Jev 1.14's image input and Box questions.

## How a request becomes questions, and what counts as a fact

A question gets one lookup for what it asks, plus one per part it raises, such as volume or errors. A build, a plan or pasted code gets 3 to 8 questions, one per part.

A fact is one statement from TypeSafe's docs: how something works, or what the API allows or requires. Jev Sources adds none of its own.

The accuracy test's answer key lists the facts each request needs: without them, the model would answer or build wrong. A fact counts as handed over when a printed section states it.

## How accurate it is

A held-out test compared this version with the one before on 109 requests the routing never saw. A script scored each version's output against a key Claude Opus wrote from the docs, blind to which version printed what.

| Measure (held-out, n = 109) | Before | This version | Change (97.5% interval), or limit |
|---|---|---|---|
| Fact recall: share of each request's needed facts handed over | 71% | 81% | +10 points (7 to 14) |
| Section precision: share of printed sections the key marked relevant | 46% | 43% | −2 points (interval low end −4; allowed drop 7) |
| Tokens printed | 1x | 1.77x | max 2.5x |

This version dropped no fact the earlier one handed over.

The next table uses the development set (124 requests the changes were chosen on); held-out results by kind stay sealed until the next test.

| Fact recall by kind | Requests | Before | This version | Change (95% interval) |
|---|---|---|---|---|
| SDK code names | 30 | 36% | 51% | +14.5 points (10.4 to 18.7) |
| Briefs for a subagent | 20 | 68% | 82% | +14.6 points (7.5 to 22.7) |
| Questions | 35 | 76% | 88% | +12.0 points (4.5 to 21.2) |
| Builds | 30 | 82% | 90% | +8.1 points (2.8 to 14.7) |
| Code reviews (small sample) | 9 | 74% | 79% | +4.9 points (0.8 to 10.1) |
| All kinds | 124 | 66% | 78% | +11.5 points (8.5 to 14.9) |

Both tables measure `jev.py` once it runs; `scripts/firing_report.py` shows how often the reminder hook leads to a `jev.py` run.

**[Read the full eval here](https://tiffygk.github.io/jev-mode/evals/2026-12-jev-sources-retrieval/)**

## Install and use

Needs Claude Code or Codex, git and Python 3.8+. Meaning matching needs model2vec, installed by the first refresh.

Claude Code plugin, with hooks:

```
claude plugin marketplace add tiffygk/jev-mode
claude plugin install jev-sources@jev-mode
```

Codex plugin:

```
codex plugin marketplace add tiffygk/jev-mode
codex plugin add jev-sources@jev-mode
```

Then ask your agent to refresh. Codex runs no plugin hooks: have it run `scripts/codex_hooks.py install`. By copy (Codex: `~/.agents/skills/` throughout):

```
git clone https://github.com/tiffygk/jev-mode
mkdir -p ~/.claude/skills
cp -r jev-mode/jev-sources ~/.claude/skills/
bash ~/.claude/skills/jev-sources/refresh.sh --fetch
python3 ~/.claude/skills/jev-sources/scripts/jev.py "can I put 30 passages in one call?"
```

Copy installs add hooks by hand: [`hooks/install-hooks.md`](hooks/install-hooks.md).

To install every jev-mode skill at once, see the [repo README](../README.md#install).

## Limits

A page TypeSafe edits without updating its sitemap date stays stale until a full refresh (`refresh.sh --fetch`). A question worded unlike the docs can miss its section. Not affiliated with TypeSafe.

## License

PolyForm Noncommercial 1.0.0: free for personal and noncommercial use, with credit. Company or paid use needs a commercial license: [open an issue](https://github.com/tiffygk/jev-mode/issues).
