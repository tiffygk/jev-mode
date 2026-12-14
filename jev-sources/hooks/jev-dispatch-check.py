#!/usr/bin/env python3
"""PreToolUse (Agent): an agent brief about Jev must carry the JEV-SOURCES block, so the agent reads and cites sources.
A brief that mentions Jev but makes no claim about it (a copy edit, a question about other tooling) may instead carry
`NO-JEV-CLAIMS: <reason>`; each opt-out is logged so misuse shows up in the log (2026-10-06: three such briefs were refused)."""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from jev_terms import JEV, JEV_ID, MARKER, OPTOUT, BRIEF, topic_text, repo_chore, log, log_event, keep_client_logs_private

def main():
    try:
        p = json.load(sys.stdin)
    except Exception:
        return 0
    if not isinstance(p, dict):
        return 0
    ti = p.get("tool_input") if isinstance(p.get("tool_input"), dict) else {}
    prompt = ti.get("prompt") or ""
    if not isinstance(prompt, str):
        return 0
    sid, desc = p.get("session_id"), str(ti.get("description") or "")[:80]
    topic = topic_text(prompt)
    if not (JEV.search(topic) or JEV_ID.search(topic)):  # not about Jev: allowed (a jev_ name in code counts, step 4.8)
        log_event("dispatch", session=sid, decision="not_jev", desc=desc)
        return 0
    if MARKER in prompt:  # about Jev and carries the block: allowed
        log_event("dispatch", session=sid, decision="allow", desc=desc)
        return 0
    m = OPTOUT.search(prompt)
    if m:
        log_event("dispatch", session=sid, decision="optout", desc=desc)
        log("jev-dispatch-check", f"OPTOUT session={p.get('session_id')} reason={m.group(1).strip()[:100]!r}")
        return 0
    if repo_chore(prompt):  # a CI, version-control or file-move chore that only mentions Jev (step 4.8): allowed
        log_event("dispatch", session=sid, decision="chore", desc=desc)
        return 0
    rule = os.environ.get("JEV_DISPATCH_RULE")  # a built rule filters the briefs this check would refuse
    if rule:
        try:
            import firing
            if rule in firing.INTENT_RULES:  # these ask Jev, and the client logs its own fallback line
                keep_client_logs_private(sid)
            quiet = rule in firing.HOOK_RULES + firing.INTENT_RULES and not firing.decide(prompt, rule, hook="dispatch")[0]
            if rule in firing.HOOK_RULES:  # a free rule that fell back (no meaning model) keeps its answer; say so once
                for why in firing.take_fallbacks():
                    log_event("jev_fallback", session=sid, reason=why, rule=rule, hook="dispatch")
            if quiet:
                log_event("dispatch", session=sid, decision="rule_quiet", rule=rule, desc=desc)
                return 0
        except (Exception, SystemExit) as e:  # a fault in the rule (an unknown setup name exits) keeps today's refusal
            log_event("jev_fallback", session=sid, reason=f"rule fault: {type(e).__name__}", rule=rule, hook="dispatch")
    log_event("dispatch", session=sid, decision="deny", desc=desc)
    log("jev-dispatch-check", f"DENY session={p.get('session_id')} desc={ti.get('description')!r}")
    reason = ("jev-dispatch-check: this agent brief is about Jev but has no source-reading block, so its findings "
              "would rest on memory. Add this line to the brief and dispatch again:\n" + BRIEF
              + "\nIf the agent makes no claim about Jev (a copy edit, a question about other tooling), add instead a line "
                "`NO-JEV-CLAIMS: <why>`.")
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                             "permissionDecisionReason": reason}}))
    return 0

if __name__ == "__main__":
    sys.exit(main())
