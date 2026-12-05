"""Render the ledger into files Claude Code already reads, and one file people read.

- CLAUDE.md: a managed block between the markers below, for active rulings with no scope (max 40 lines).
  Text outside the block is never touched. No block is created when there is nothing to put in it.
- .claude/rules/immune-<scope>.md: active rulings scoped to paths, with `paths:` frontmatter, so
  Claude Code loads them only when it works on a matching file. Stale immune-*.md files are removed.
- .immune/CASEBOOK.md: one paragraph per ruling, whatever its status.
Adopted rulings (lines already in the project's own files) are not rendered again: they live in place.

Every rendered line carries who, when, why and scope. No timestamps of its own and a stable order,
so rendering twice changes nothing.
"""
import json
import os
import re

from . import ledger
from .scrub import env_values, scrub

START, END = "<!-- immune:start -->", "<!-- immune:end -->"
MAX_LINES = 40


def scope_label(r):
    s = r["scope"]
    parts = [f"{k} {', '.join(s[k])}" if k != "paths" else ", ".join(s[k]) for k in ("paths", "tasks", "tools") if s[k]]
    label = "; ".join(parts) or "whole project"
    e = r.get("expires") or {}
    return label + (f"; until {e['type']} {e['arg']}" if e.get("type", "never") != "never" else "")


def line(r):
    return (f"- {r['text']} (why: {r['why']}; {r['who']}, {r['when'][:10]}; "
            f"scope: {scope_label(r)}; {r['id']})")


def order(rulings):
    return sorted(rulings, key=lambda r: (r["when"], r["id"]))


def slug(paths):
    s = re.sub(r"[^a-z0-9]+", "-", paths[0].lower().replace("*", "")).strip("-") or "root"
    return s if len(paths) == 1 else f"{s}-{len(paths)}"


def write_if_changed(target, text):
    if os.path.exists(target) and ledger.read(target) == text:
        return False
    os.makedirs(os.path.dirname(target), exist_ok=True)
    ledger.write_atomic(target, text)
    return True


def claude_md(project, rulings, env):
    target = os.path.join(project, "CLAUDE.md")
    old = ledger.read(target)
    has_block = START in old and END in old
    if not rulings and not has_block:
        return False
    lines = [line(r) for r in order(rulings)]
    if len(lines) > MAX_LINES:
        extra = len(lines) - (MAX_LINES - 1)
        lines = lines[:MAX_LINES - 1] + [f"- …and {extra} more in .immune/CASEBOOK.md"]
    block = scrub("\n".join([START, "## Project rulings (kept by Immune)", *lines, END]), env)
    if has_block:
        new = old[:old.index(START)] + block + old[old.index(END) + len(END):]
    else:
        new = (old.rstrip("\n") + "\n\n" if old.strip() else "") + block + "\n"
    return write_if_changed(target, new)  # only the block is ours to scrub


def rule_files(project, rulings, env):
    folder = os.path.join(project, ".claude", "rules")
    groups = {}
    for r in rulings:
        groups.setdefault(slug(sorted(r["scope"]["paths"])), []).append(r)
    wanted, changed = set(), False
    for key, group in sorted(groups.items()):
        paths = sorted({p for r in group for p in r["scope"]["paths"]})
        name = f"immune-{key}.md"
        wanted.add(name)
        text = "\n".join(["---", f"paths: {json.dumps(list(paths))}", "---",
                          "# Project rulings for these files (kept by Immune)", "",
                          *[line(r) for r in order(group)]]) + "\n"
        changed |= write_if_changed(os.path.join(folder, name), scrub(text, env))
    if os.path.isdir(folder):
        for name in os.listdir(folder):
            if name.startswith("immune-") and name.endswith(".md") and name not in wanted:
                os.remove(os.path.join(folder, name))
                changed = True
    return changed


def casebook(project, rulings, env):
    paras = ["# Casebook", "", "Every ruling Immune keeps for this project, oldest first.", ""]
    for r in order(rulings):
        paras.append(
            f"**{r['id']}** ({r['kind']}, {r['status']}). {r['text']} {r['who']} said so on {r['when'][:10]} "
            f"because {r['why']} It applies to: {scope_label(r)}. Source: \"{r['source']['quote']}\" "
            f"(session {r['source']['session'][:8]}). Hits: {r['hits']}, violations: {r['violations']}"
            + (f", overruled by {r['overruled_by']}" if r.get("overruled_by") else "") + "."
            + (f" Lives in {r['file']}." if r.get("origin") == "adopted" else "")
            + (f" Note: {r['proof']}." if r.get("proof") else ""))
        paras.append("")
    return write_if_changed(os.path.join(ledger.home(project), "CASEBOOK.md"), scrub("\n".join(paras), env))


def render(project):
    """Write all three outputs from the ledger. Returns True if any file changed."""
    env = env_values(project)
    all_rulings = list(ledger.load(project).values())
    active = [r for r in all_rulings if r["status"] == "active" and r.get("origin") != "adopted"]
    unscoped = [r for r in active if not any(r["scope"].values())]
    scoped = [r for r in active if r["scope"]["paths"]]
    changed = claude_md(project, unscoped, env)
    changed |= rule_files(project, scoped, env)
    if all_rulings:
        changed |= casebook(project, all_rulings, env)
    return changed
