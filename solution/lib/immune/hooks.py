"""One handler per hook event. Each returns the JSON to print, or None.

SessionStart       adopt + dream (catch-up), then the standing instruction and any notes
UserPromptSubmit   keyword safety net (marks a pending decision) + task-scoped recall
PreToolUse         auto-allow `immune` itself, guards (warn, then deny), scoped recall
PostToolUse        filing seen, antibodies (failure then fix; also a failure hidden by a pipe), dream after
                   git / manifest edits
PostToolUseFailure record the failure (scrubbed, capped)
Stop               ask once to file a pending decision, then dream
PreCompact, SessionEnd   nothing heavy (SessionEnd is cut off after ~1s, see dream)
"""
from . import dream, expiry, guard, ledger, render, scope, sense
from .scrub import env_values, scrub

STANDING = """Immune keeps this project's memory between sessions. Whenever the user states a decision, convention, preference, correction or temporary rule (even in passing), or you learn how this project really works, file it straight away with one Bash call (single quotes; no other command in the same call):
immune add --text '<the rule, as an instruction>' --why '<the reason they gave, or: not stated>' --who '<who decided: the user, or the person they name, e.g. Maria (finance) via the user>' --quote '<their exact words>' [--paths 'src/billing/**'] [--tasks deploy] [--tools 'git push'] [--expires branch-merged:<branch>|date-passed:YYYY-MM-DD|tag-exists:<tag>|file-deleted:<path>] [--overrules '<id, or words of the line it replaces>']
Scope it to the folders, tasks or tools it is meant for; leave scope out only for project-wide rules. If it changes an existing instruction (in CLAUDE.md, a rules file or `immune list`), pass --overrules so the old line is replaced, not contradicted. Do not file greetings, small talk or one-off requests. Do not edit CLAUDE.md or .claude/rules yourself to record these: Immune updates them. After filing, say in one short line what you kept."""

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
    text = STANDING + ("\n\nImmune changes since last time:\n- " + "\n- ".join(notes) if notes else "")
    return ctx("SessionStart", text)


def prompt_submit(project, sid, event):
    prompt = event.get("prompt") or ""
    state = ledger.session(project, sid)
    env = env_values(project)
    state["last_prompt"] = scrub(prompt, env)[:500]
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
    if tool == "Bash" and sense.program(cmd) == "immune" and not sense.unsafe_shell(cmd):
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
    if words[:2] == ["immune", "add"]:
        state.pop("pending", None)
        ledger.save_session(project, sid, state)
        mine = [dict(r, source=dict(r["source"], session=sid)) for r in ledger.load(project).values()
                if r["source"].get("session") == "unknown"]
        if mine:
            ledger.append(project, *mine)
        return None
    ledger.save_session(project, sid, state)
    response = event.get("tool_response")
    output = "\n".join(str(response.get(k) or "") for k in ("stderr", "stdout")) if isinstance(response, dict) \
        else str(response or "")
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
            lesson(project, sid, e, cmd)
            dream.dream(project, sid)
            return None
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
                "with `immune add` (who, why, their words, scope, expiry). If it was only a one-off request, "
                "file nothing and repeat your previous answer as it was."}
    dream.dream(project, sid)
    return None


HANDLERS = {"SessionStart": session_start, "UserPromptSubmit": prompt_submit, "PreToolUse": pre_tool,
            "PostToolUse": post_tool, "PostToolUseFailure": post_tool_failure, "Stop": stop}
