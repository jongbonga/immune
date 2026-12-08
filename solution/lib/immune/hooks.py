"""One handler per hook event. Each returns the JSON to print, or None.

SessionStart       adopt + dream (catch-up), then the standing instruction and any notes
UserPromptSubmit   keyword safety net (marks a pending decision) + task-scoped recall; keeps the user's
                   words for this session (scrubbed, capped) so a filing can be checked against them
PreToolUse         auto-allow `immune` itself, guards (warn, then deny), scoped recall
PostToolUse        filing seen and reviewed (who really said it, how wide they meant it), antibodies (failure
                   then fix; also a failure hidden by a pipe), dream after git / manifest edits
PostToolUseFailure record the failure (scrubbed, capped)
Stop               ask once to file a pending decision, then dream
PreCompact, SessionEnd   nothing heavy (SessionEnd is cut off after ~1s, see dream)
"""
import re
import shlex

from . import dream, expiry, guard, ledger, render, scope, sense
from .scrub import env_values, scrub

STANDING = """Immune keeps this project's memory between sessions. Whenever the user states a decision, convention, preference, correction or temporary rule (even in passing), or you learn how this project really works, file it straight away with one Bash call (single quotes; no other command in the same call):
{immune} add --text '<the rule, as an instruction>' --why '<the reason they gave, or: not stated>' --who '<who decided: the user, or the person they name, e.g. Maria (finance) via the user; Claude if you worked it out yourself>' --quote '<their exact words; for your own finding, what you saw>' [--paths 'src/billing/**'] [--tasks deploy] [--tools 'git push'] [--expires branch-merged:<branch>|date-passed:YYYY-MM-DD|tag-exists:<tag>|file-deleted:<path>] [--overrules '<id, or words of the line it replaces>']
Who: credit a person only with what they said. A question or a request is not a decision. What you found out yourself (from the code, a command that failed, a rename) is filed with --who Claude and a quote of what you saw.
Scope: take it from their words, not from the file you happen to be working on. Scope a rule to folders, tasks or tools only when they limited it ("in src/billing", "when deploying"). If they said all, always or everywhere, or named no place, it is project-wide: leave scope out.
If it changes an existing instruction (in CLAUDE.md, a rules file or `immune list`), pass --overrules so the old line is replaced, not contradicted. Do not file greetings, small talk or one-off requests. Do not edit CLAUDE.md or .claude/rules yourself to record these: Immune updates them.
Always call Immune by that full path: a bare `immune` is not always on PATH. Where Immune's other messages say `immune ...`, they mean the same program.
File before you write your answer. The last message of your turn is your full answer to what they asked, ending with one short line on what you kept. The kept line alone is right only when they asked for nothing else."""

AFTER_FILING = ("Immune: your closing message of this turn must stand alone as the answer to what the user asked. "
                "If your answer is in an earlier message of this turn, give it again in the closing message (some "
                "clients show only the last one), then add one short line on what you kept. The kept line alone "
                "is right only when they asked for nothing else.")
SAID_EACH, SAID_ALL = 4000, 24000  # characters of the user's own prompts kept per session

MANIFESTS = ("package.json", "Makefile", "makefile", "GNUmakefile", "CLAUDE.md")
TREE_COMMANDS = ("git", "mv", "rm", "npm", "pnpm", "yarn", "make")


def ctx(event_name, text, **extra):
    out = {"hookSpecificOutput": dict({"hookEventName": event_name}, **extra)}
    if text:
        out["hookSpecificOutput"]["additionalContext"] = text[:9000]
    return out


def session_start(project, sid, event):
    state = ledger.session(project, sid)
    if event.get("source") == "compact":
        state["injected"] = []  # the context that held them is gone
    ledger.save_session(project, sid, state)
    notes = dream.dream(project, sid, adopt_first=True)
    text = STANDING.replace("{immune}", shlex.quote(sense.LAUNCHER)) + ("\n\nImmune changes since last time:\n- " + "\n- ".join(notes) if notes else "")
    return ctx("SessionStart", text)


def prompt_submit(project, sid, event):
    prompt = event.get("prompt") or ""
    state = ledger.session(project, sid)
    env = env_values(project)
    clean = scrub(prompt, env)
    state["last_prompt"] = clean[:500]
    said = state.setdefault("said", [])
    said.append(clean[:SAID_EACH])
    while len(said) > 1 and sum(len(s) for s in said) > SAID_ALL:
        said.pop(0)
        state["said_cut"] = True
    if len(clean) > SAID_EACH:
        state["said_cut"] = True  # not everything they wrote is here, so review() will not judge by it
    parts = []
    level = sense.score(prompt)
    if level == "strong":
        state["pending"] = {"quote": scrub(prompt, env)[:300], "at": ledger.now()}
    if level:
        parts.append("Immune: this message may state a decision, rule or correction. If it does, file it with "
                     "`immune add` before you finish (who, why, their words, scope, expiry). If it is a one-off "
                     "request, ignore this.")
    recalled = scope.recall(project, state, ledger.active(project), render.line, prompt=prompt)
    if recalled:
        parts.append(recalled)
    ledger.save_session(project, sid, state)
    return ctx("UserPromptSubmit", "\n\n".join(parts)) if parts else None


def pre_tool(project, sid, event):
    tool, tin = event.get("tool_name"), event.get("tool_input") or {}
    cmd = tin.get("command") or ""
    if tool == "Bash" and sense.ours(sense.program(cmd)) and not sense.unsafe_shell(cmd):
        return ctx("PreToolUse", "", permissionDecision="allow", permissionDecisionReason="Immune's own memory command")
    rulings = ledger.active(project)
    hit = guard.check(project, rulings, tool, tin)
    if hit:
        r, decision = hit
        ledger.update(project, r["id"], violations=r.get("violations", 0) + 1)
        msg = guard.message(r, decision)
        if decision == "deny":
            out = ctx("PreToolUse", "", permissionDecision="deny", permissionDecisionReason=msg)
            out["systemMessage"] = msg
            return out
    state = ledger.session(project, sid)
    recalled = scope.recall(project, state, rulings, render.line, tool_name=tool, tool_input=tin,
                            prompt=state.get("last_prompt"))
    ledger.save_session(project, sid, state)
    text = "\n\n".join(t for t in (msg if hit else "", recalled) if t)
    if not text:
        return None
    out = ctx("PreToolUse", text)
    if hit:
        out["systemMessage"] = msg
    return out


def lesson(project, sid, failed, worked):
    toks = [t for t in sense.words(failed["cmd"]) if not t.startswith("-")]
    bad = " ".join(toks[:3] if len(toks) > 2 and toks[1] in ("run", "exec") else toks[:2])
    good = sense.bare(worked)[:80]
    text = f"Use `{good}`, not `{bad}`."
    scope_ = {"paths": [], "tasks": [], "tools": []}
    guard_ = sense.derive_guard(text, scope_)
    if guard_ and guard.matches(guard_, project, "Bash", {"command": good}):
        guard_ = None  # the fix itself must never be blocked
    code = f"exit {failed['exit']}: " if failed.get("exit") is not None else ""  # no code when a pipe hid it
    r = ledger.new(text, f"`{bad}` fails in this project ({code}{failed.get('sig')})",
                   "Immune (seen in a session)", {"session": sid, "quote": f"{failed['cmd']} -> {failed.get('sig')}"},
                   scope_, kind="antibody", anchors=expiry.live_anchors(project, text), guard=guard_)
    ledger.append(project, r)
    ledger.add_event(project, {"kind": "fixed", "session": sid, "n": failed["n"], "by": good, "ruling": r["id"]})
    return r


def review(project, sid, state, output):
    """After `immune add` in a session: the new rulings get their session, and two things the user's own
    words do not back are put right in the rulings this call reported as kept. A rule that names something
    they never wrote, filed as theirs, is credited to Claude (or to whoever made the rule it updates,
    "updated by Claude"). A folder scope that neither the rule nor the quote names, on a rule that speaks of
    everything, is dropped. A ruling filed by hand outside a session is never touched. Returns notes for Claude."""
    rulings = ledger.load(project)
    new_ids = set(re.findall(r"\bkept (r-[0-9a-f]{8})\b", output or ""))
    said = [] if state.get("said_cut") else state.get("said") or []
    snaps, notes = [], []
    for r in rulings.values():
        fixed = dict(r, source=dict(r["source"], session=sid)) if r["source"].get("session") == "unknown" else dict(r)
        if r["id"] in new_ids and r["status"] == "active":
            proof = []
            who = r["who"].strip().lower()
            theirs = re.match(r"(the )?user\b", who)  # "the user", "the user (via the rename)"; a named person is left alone
            things = sense.unsaid(r["text"], r["source"]["quote"], said) if said and theirs else []
            if things or who == "claude":
                prior = [rulings[i]["who"] for i in r.get("overrules") or []
                         if i in rulings and not re.search(r"claude|immune", rulings[i]["who"], re.I)]
                fixed["who"] = f"{prior[0]}, updated by Claude" if prior else \
                    "Claude (own finding, not said by the user)" if things else r["who"]
            if things:
                named = ", ".join(f"`{t}`" for t in things)
                proof.append(f"credited to Claude, the user's words in the session never mention {named}")
                notes.append(f"Immune: {r['id']} is kept as your own finding ({fixed['who']}), not as the user's "
                             f"decision: their words never mention {named}. If they did decide it, file it again "
                             f"with their exact words in --quote and --overrules {r['id']}.")
            carried = {p for i in r.get("overrules") or [] if i in rulings
                       and str(rulings[i].get("proof") or "").startswith("missing:")  # it went stale
                       for p in rulings[i]["scope"]["paths"]}
            dropped = [] if (r.get("guard") or {}).get("paths") else \
                [p for p in sense.unnamed_paths(r["text"], r["source"]["quote"], r["scope"]["paths"])
                 if p not in carried]  # a scope carried over from the ruling it replaces was not Claude's guess
            if dropped:
                fixed["scope"] = dict(r["scope"], paths=[p for p in r["scope"]["paths"] if p not in dropped])
                proof.append(f"scope {', '.join(dropped)} dropped, the rule speaks of everything and neither it nor "
                             f"the quoted words name that folder")
                notes.append(f"Immune: {r['id']} is kept for {render.scope_label(fixed)}, not only for "
                             f"{', '.join(dropped)}: the rule speaks of everything, and neither it nor the quoted "
                             f"words name that folder. If the user did limit it, file it again with the limit in "
                             f"--text and --overrules {r['id']}.")
            if proof:
                fixed["proof"] = "Immune: " + "; ".join(proof)
        if fixed != r:
            snaps.append(fixed)
    if snaps:
        ledger.append(project, *snaps)
        dream.dream(project, sid)
    return notes


def post_tool(project, sid, event):
    tool, tin = event.get("tool_name"), event.get("tool_input") or {}
    if tool != "Bash":
        if any((tin.get("file_path") or "").endswith("/" + m) for m in MANIFESTS):
            dream.dream(project, sid, adopt_first=True)
        return None
    state = ledger.session(project, sid)
    state["bash_n"] = state.get("bash_n", 0) + 1
    cmd = tin.get("command") or ""
    words = sense.words(cmd)
    response = event.get("tool_response")
    output = "\n".join(str(response.get(k) or "") for k in ("stderr", "stdout")) if isinstance(response, dict) \
        else str(response or "")
    if words[1:2] == ["add"] and sense.ours(words[0]):
        state.pop("pending", None)
        ledger.save_session(project, sid, state)
        return ctx("PostToolUse", "\n".join(review(project, sid, state, output) + [AFTER_FILING]))
    ledger.save_session(project, sid, state)
    sig = sense.masked_failure(cmd, output)
    if sig:  # `make test 2>&1 | head` "succeeds": the pipe hid the exit code, the output still says it failed
        ledger.add_event(project, {"kind": "fail", "session": sid, "n": state["bash_n"], "when": ledger.now(),
                                   "cmd": sense.bare(cmd)[:300], "exit": None, "sig": sig, "env": True,
                                   "masked": True})
        return None
    cmd = sense.bare(cmd)
    evs = ledger.events(project)
    fixed = {e["n"] for e in evs if e.get("kind") == "fixed" and e.get("session") == sid}
    for e in reversed(evs):
        if (e.get("kind") == "fail" and e.get("session") == sid and e.get("env") and e["n"] not in fixed
                and state["bash_n"] - e["n"] <= 3 and sense.fixes(e["cmd"], cmd)):
            r = lesson(project, sid, e, cmd)
            dream.dream(project, sid)
            r = ledger.load(project).get(r["id"]) or r
            kept = r.get("overruled_by") or r["id"]  # an older, identical lesson may have taken it in
            return ctx("PostToolUse", f"Immune: learned from that failure and kept it as {kept}: {r['text']} "
                                      f"(why: {r['why']}). It is filed: do not file it again with `immune add`.")
    if sense.program(cmd) in TREE_COMMANDS:
        dream.dream(project, sid)
    return None


def post_tool_failure(project, sid, event):
    if event.get("tool_name") != "Bash" or event.get("is_interrupt"):
        return None
    state = ledger.session(project, sid)
    state["bash_n"] = state.get("bash_n", 0) + 1
    ledger.save_session(project, sid, state)
    code, sig = sense.parse_failure(event.get("error"))
    ledger.add_event(project, {"kind": "fail", "session": sid, "n": state["bash_n"], "when": ledger.now(),
                               "cmd": sense.bare((event.get("tool_input") or {}).get("command", ""))[:300], "exit": code,
                               "sig": sig, "env": sense.is_env_failure(code, sig)})
    return None


def stop(project, sid, event):
    state = ledger.session(project, sid)
    if state.get("pending") and not event.get("stop_hook_active"):
        quote = state.pop("pending")["quote"]
        ledger.save_session(project, sid, state)
        return {"decision": "block", "reason":
                f"Immune: the user said \"{quote}\". If that states a decision, rule or correction, file it now "
                "with `immune add` (who, why, their words, scope, expiry), then give your previous answer again "
                "in full with one short line on what you kept. If it was only a one-off request, file nothing "
                "and repeat your previous answer as it was."}
    dream.dream(project, sid)
    return None


HANDLERS = {"SessionStart": session_start, "UserPromptSubmit": prompt_submit, "PreToolUse": pre_tool,
            "PostToolUse": post_tool, "PostToolUseFailure": post_tool_failure, "Stop": stop}
