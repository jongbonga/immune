"""Which rulings matter right now.

Path scopes are also served by Claude Code itself through .claude/rules/immune-*.md (`paths:`
frontmatter; the spike showed they load on Read). Task and tool scopes are in no file, so they reach
Claude only here: as additionalContext from UserPromptSubmit (task words in the prompt, or a prompt
about the same thing as a scoped ruling) and
PreToolUse (tool name, command, file paths). Each ruling is injected at most once per session, and
one injection stays under BUDGET characters (Claude Code caps hook context at 10,000).
"""
import os
import re

from . import sense

BUDGET = 6000


def glob_re(glob):
    glob = glob.strip().lstrip("./")
    out, i = "", 0
    while i < len(glob):
        if glob[i:i + 3] == "**/":
            out, i = out + "(?:.*/)?", i + 3
        elif glob[i:i + 2] == "**":
            out, i = out + ".*", i + 2
        elif glob[i] == "*":
            out, i = out + "[^/]*", i + 1
        elif glob[i] == "?":
            out, i = out + "[^/]", i + 1
        else:
            out, i = out + re.escape(glob[i]), i + 1
    return re.compile("^" + out + "(?:/.*)?$")


def path_matches(rel, globs):
    return any(glob_re(g).match(rel) for g in globs)


def rel_path(project, p):
    p = os.path.normpath(os.path.join(project, p)) if not os.path.isabs(p) else os.path.normpath(p)
    proj = os.path.realpath(project)
    for base in (os.path.normpath(project), proj):
        if p == base or p.startswith(base + os.sep):
            return os.path.relpath(p, base)
    real = os.path.realpath(p)
    return os.path.relpath(real, proj) if real.startswith(proj + os.sep) else None


def tool_paths(project, tool_input):
    """Project-relative paths a tool call touches."""
    raw = [tool_input.get(k) for k in ("file_path", "path", "notebook_path") if tool_input.get(k)]
    if tool_input.get("command"):
        raw += [w for w in sense.words(tool_input["command"]) if ("/" in w or "." in w) and not w.startswith("-")]
    out = []
    for p in raw:
        r = rel_path(project, p)
        if r and not r.startswith(".."):
            out.append(r)
    return out


def task_hit(tasks, text):
    text = (text or "").lower()
    return any(re.search(r"\b" + re.escape(t.lower().rstrip("s")), text) for t in tasks)


def tool_hit(tools, tool_name, command):
    for t in tools:
        if t == tool_name or (command and re.search(sense.phrase_pattern(t), command)):
            return True
    return False


def content_words(text):
    return {w.rstrip("s") for w in re.findall(r"[a-z][a-z0-9-]{3,}", (text or "").lower())} - {
        "this", "that", "with", "from", "have", "should", "must", "when", "where", "what", "which", "here",
        "there", "about", "into", "only", "always", "never", "file", "code", "project", "please", "make"}


def topical(r, prompt):
    """The prompt talks about what the ruling is about (two or more shared content words)."""
    return len(content_words(r["text"]) & content_words(prompt)) >= 2


def relevant(rulings, project, tool_name=None, tool_input=None, prompt=None):
    """Rulings whose scope matches this moment. Unscoped rulings are already in CLAUDE.md, so never here."""
    tool_input = tool_input or {}
    paths = tool_paths(project, tool_input) if tool_name else []
    command = tool_input.get("command")
    out = []
    for r in rulings:
        s = r["scope"]
        if (s["paths"] and any(path_matches(p, s["paths"]) for p in paths)) or \
           (s["tasks"] and task_hit(s["tasks"], prompt)) or \
           (s["tools"] and tool_name and tool_hit(s["tools"], tool_name, command)) or \
           (not tool_name and any(s.values()) and topical(r, prompt)):
            out.append(r)
    return out


def recall(project, state, rulings, line, **moment):
    """Context text for rulings relevant now and not yet injected this session; marks them injected."""
    seen = set(state.setdefault("injected", []))
    picked, text = [], ""
    for r in relevant(rulings, project, **moment):
        if r["id"] in seen:
            continue
        add = line(r) + "\n"
        if len(text) + len(add) > BUDGET:
            break
        text += add
        picked.append(r["id"])
    state["injected"] += picked
    return ("Immune: project rulings for what you are doing now:\n" + text) if text else ""
