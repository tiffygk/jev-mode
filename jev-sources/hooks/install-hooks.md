# Installing the hooks (optional)

Five hooks go with the skill: a reminder and a dispatch check that keep Claude reading sources on Jev work, a ledger, a reader check and an answer check (all below). The Claude Code plugin install adds all five automatically; don't also add them to `settings.json`, or both fire. For a copy install, add the first two to `~/.claude/settings.json` under `"hooks"`:

```json
"UserPromptSubmit": [
  {"hooks": [{"type": "command", "command": "python3 ~/.claude/skills/jev-sources/hooks/jev-prompt-reminder.py"}]}
],
"PreToolUse": [
  {"matcher": "Agent", "hooks": [{"type": "command", "command": "python3 ~/.claude/skills/jev-sources/hooks/jev-dispatch-check.py"}]}
]
```

- `jev-prompt-reminder.py` adds a reminder to route and read when a message mentions Jev, and passes on any new-page notice from `check_new.py`. It never blocks.
- `jev-dispatch-check.py` refuses a subagent brief about Jev that lacks the `JEV-SOURCES:` line, and prints the line to add. A brief that makes no claim about Jev can carry `NO-JEV-CLAIMS: <why>` on its own line instead; each opt-out is logged.

The hooks need the skill's `jev-sources/scripts/` folder beside `hooks/` (a copy install keeps both): their log folders and reminder state are made by `scripts/jev_client.py`.

Each hook logs what it did to `~/.claude/hooks/<name>.log` (or `$JEV_HOOK_LOG_DIR`).

A third hook, `jev-ledger.py`, keeps a record of which sections were routed and read. After each Bash command that runs `route.py`, `read.py` or `jev.py`, it appends one line to `<data>/logs/ledger/<hash of the session id>.jsonl`, with the time, session, folder, the event (`routed` or `read`) and the `path#heading` of each section. It stays on this machine, sends nothing, prints nothing and never blocks; `JEV_LOG=off` turns it off. The plugin install adds it. For a copy install, add it by hand to `~/.claude/settings.json` under `"hooks"`:

```json
"PostToolUse": [
  {"matcher": "Bash", "hooks": [{"type": "command", "command": "python3 ~/.claude/skills/jev-sources/hooks/jev-ledger.py"}]}
]
```

A fourth hook, `jev-reader-check.py`, runs when a subagent stops. It also checks any other subagent's reply that cites a library page, and sends it back once if a citation names no section. A reader subagent of a saved reading plan starts its reply with `JEV-READER: plan <id> batch <n>` on a line of its own (a short preamble before it is allowed). The hook runs `scripts/check_findings.py` on that reply, for that batch only. If a quote is altered, a finding is outside the batch, a line holds 8 words in a row from a section of the batch, the reply carries more than 600 characters outside its finding lines, there are more than 12 findings, there are none, or the batch number is not in the plan, it blocks the stop once for that agent and prints the failing lines, so the reader fixes them while it still holds the pages. The reason never carries section text and is at most 4,000 characters. The same agent's next stop passes (the loop guard; state in `<data>/logs/reader_check_state.json`, owner-only, the newest 500 agent ids, and an empty lock file beside it). A reply with `FINDING:` lines but no `JEV-READER:` line is sent back once to add it. A reply with neither passes silently; a missing plan file or any fault passes with no output and is logged. It logs counts, never the reply, to `<data>/logs/reader_check.jsonl`; `JEV_LOG=off` turns the log off. It is a quality check, not a security boundary: after 15 seconds Claude Code lets the reply through. The plugin install adds it. For a copy install, add it by hand to `~/.claude/settings.json` under `"hooks"`:

```json
"SubagentStop": [
  {"hooks": [{"type": "command", "command": "python3 ~/.claude/skills/jev-sources/hooks/jev-reader-check.py", "timeout": 15}]}
]
```

A fifth hook, `jev-answer-check.py`, checks replies that cite the library or mention Jev. A citation that names no section, or a quote not found in the section it cites, sends the reply back once to fix. The user's own text goes in backticks, not quotation marks. It logs counts to `<data>/logs/answer_check.jsonl`; `JEV_LOG=off` turns the log off. The plugin install adds it. For a copy install, add it by hand:

```json
"Stop": [
  {"hooks": [{"type": "command", "command": "python3 ~/.claude/skills/jev-sources/hooks/jev-answer-check.py", "timeout": 15}]}
]
```

## Logs and settings

The reminder logs every decision, fire or skip, to `<data>/logs/reminder.jsonl`: the session, the rule, the matched words and the first 120 characters of the message. The dispatch check logs each decision to `<data>/logs/dispatch.jsonl`, the reader check to `<data>/logs/reader_check.jsonl`. `<data>` is `$JEV_SOURCES_DATA`, else `~/.claude/jev-sources-data`. The logs stay on your machine.

- `JEV_LOG=off` turns these logs off.
- `JEV_FIRE_RULE=<rule>` runs another rule from `hooks/firing.py`, for testing. An unknown name falls back to the default. The session state keeps at most 10 Jev words of 40 characters from each fire, so under `once_per_topic` or `combined` a repeat with more words than that fires again.
- `JEV_FIRE_RULE` and `JEV_DISPATCH_RULE` each take `examples`, `intent-docs` or `intent-router` (the built rules; `JEV_FIRE_RULE` also takes the older rules above). `JEV_DISPATCH_RULE` is read by the dispatch check only: set, the rule decides which refused briefs are allowed anyway, and a brief the check allows is never touched. Each rule runs only where the hook's shipped rule acts (on the prompt hook where `skip_mentions`, the file's `intent_base`, fires; on the dispatch check where it refuses) and reads its cutoffs from `hooks/hook_cutoffs.json`; `intent-docs` and `intent-router` ask Jev and need `TYPESAFE_API_KEY`, `examples` asks Jev nothing. Unset, both hooks keep the shipped rule, and any Jev failure keeps its answer and logs one line to `<data>/logs/jev_fallback.jsonl`. `examples` falls back the same way, to the shipped rule with one line there, when its meaning model is missing (for example when `HF_HOME` points elsewhere). With `intent-docs` or `intent-router` on, the hook sends the first 2000 characters of the message (on the dispatch check, of the brief) to TypeSafe's API. Only email addresses and key-shaped strings are removed first; anything else in it, such as a password, a file path or code, is sent as written.
- `python3 scripts/firing_report.py [--since YYYY-MM-DD]` reports prompts, fires and reasons per day.

## In Codex

Codex runs no hooks from a plugin. Add all five to `~/.codex/hooks.json` with one command, and run it again after moving the skill folder: `python3 <skill folder>/scripts/codex_hooks.py install`. It keeps your other hooks; `remove` takes out only these. Codex runs a new hook only after you review and trust it.
