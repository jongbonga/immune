"""Stop a written rule being broken again.

A ruling's `guard` is {"tools": [...], "pattern": regex on the Bash command} or
{"tools": [...], "paths": [globs]} for hands-off files. Guards are derived narrowly when a ruling is
filed (sense.derive_guard), or given with --guard.

Checked in PreToolUse. The first breach of a ruling is allowed with a loud warning; from the second,
the call is denied with the ruling's id, who, why and the safe alternative. A denied call produces no
PostToolUse event (spike), so violations are counted here.
"""
import re

from . import scope, sense


def matches(guard, project, tool_name, tool_input):
    if not guard or tool_name not in guard.get("tools", []):
        return False
    if guard.get("paths"):
        return any(scope.path_matches(p, guard["paths"]) for p in scope.tool_paths(project, tool_input))
    command = tool_input.get("command") or ""
    if not guard.get("pattern") or sense.ours(sense.program(command)):
        return False
    try:
        return bool(re.search(guard["pattern"], command))
    except re.error:
        return False


def check(project, rulings, tool_name, tool_input):
    """(ruling, decision) for the first active ruling this call breaks, decision "warn" or "deny"; else None."""
    for r in rulings:
        if r["status"] == "active" and matches(r.get("guard"), project, tool_name, tool_input):
            return r, ("deny" if r.get("violations", 0) >= 1 else "warn")
    return None


def message(r, decision):
    g = r.get("guard") or {}
    alt = f" Do this instead: {g['alternative']}." if g.get("alternative") else ""
    head = "BLOCKED by Immune" if decision == "deny" else "WARNING from Immune: this breaks a project ruling"
    tail = (" This ruling was already broken before, so the call is blocked. If the user wants an exception, "
            "they must say so, then file it with `immune add ... --overrules " + r["id"] + "`."
            if decision == "deny" else " Next time this is blocked.")
    return (f"{head} ({r['id']}): {r['text']} Why: {r['why']} ({r['who']}, {r['when'][:10]}).{alt}{tail}")
