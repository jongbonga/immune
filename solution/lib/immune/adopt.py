"""Bring instructions already in the project into the ledger, and edit them in place.

adopt(): every SessionStart, lines of the project's CLAUDE.md (outside Immune's block and code
fences) and of .claude/rules/*.md (not immune-*) that read like instructions become rulings with
origin "adopted". Idempotent: a line already known (same file and text) is skipped; a ruling whose
line was removed by hand is retired.

apply(): when an adopted ruling is overruled (by a newer ruling, or by a staleness fix), its line is
replaced in place with the new ruling, so the file never holds both. Merged duplicates are removed.
Adopted rulings are never rendered again into Immune's own block.
"""
import os
import re

from . import expiry, ledger, render, sense
from .scrub import env_values, scrub

BULLET = re.compile(r"^(\s*(?:[-*+]|\d+[.)])\s+)(.+)$")
INSTRUCTION = re.compile(r"\b(always|never|use|don'?t|do not|must|should|prefer|avoid|run|keep|leave|only)\b", re.I)


def sources(project):
    out = [("CLAUDE.md", [])]
    folder = os.path.join(project, ".claude", "rules")
    if os.path.isdir(folder):
        for name in sorted(os.listdir(folder)):
            if name.endswith(".md") and not name.startswith("immune-"):
                text = ledger.read(os.path.join(folder, name))
                m = re.match(r"^---\n(.*?)\n---\n", text, re.S)
                paths = re.findall(r"[\"']([^\"']+)[\"']", re.search(r"paths:(.*)", m.group(1), re.S).group(1)) \
                    if m and "paths:" in m.group(1) else []
                out.append((f".claude/rules/{name}", paths))
    return out


def instruction_lines(text):
    """(index, raw line) for lines that read like instructions, outside code fences and Immune's block."""
    out, fence, managed = [], False, False
    for i, raw in enumerate(text.splitlines()):
        s = raw.strip()
        if s.startswith(render.START):
            managed = True
        if managed:
            managed = not s.startswith(render.END)
            continue
        if s.startswith("```"):
            fence = not fence
            continue
        if fence or not s or s.startswith(("#", "<", "---", "|", "paths:")):
            continue
        m = BULLET.match(raw)
        body = m.group(2) if m else s
        if 8 <= len(body) <= 400 and (m or INSTRUCTION.search(body)):
            out.append((i, raw))
    return out


def adopt(project, session_id):
    env = env_values(project)
    known = {(r.get("file"), r.get("line_text")): r for r in ledger.load(project).values() if r.get("origin") == "adopted"}
    new, gone = [], []
    for rel, paths in sources(project):
        target = os.path.join(project, rel)
        if not os.path.exists(target):
            continue
        text = ledger.read(target)
        found = instruction_lines(text)
        seen, extra = set(), set()
        for i, raw in found:
            (extra.add(i) if raw in seen else seen.add(raw))
        if extra:  # exact duplicate instructions: keep the first
            render.write_if_changed(target, "".join(l for i, l in enumerate(text.splitlines(keepends=True))
                                                    if i not in extra))
        lines = [scrub(raw, env) for i, raw in found if i not in extra]  # the ledger holds them scrubbed
        for raw in lines:
            if (rel, raw) in known:
                continue
            body = (BULLET.match(raw).group(2) if BULLET.match(raw) else raw).strip()
            scope = {"paths": paths, "tasks": [], "tools": []}
            r = ledger.new(body, f"already in {rel} when Immune adopted it", f"{rel} (existing)",
                           {"session": session_id or "adopt", "quote": body}, scope,
                           anchors=expiry.live_anchors(project, body), guard=sense.derive_guard(body, scope),
                           topic=":".join(sense.choice(body)) if sense.choice(body) else "",
                           origin="adopted", file=rel, line_text=raw)
            new.append(r)
            known[(rel, raw)] = r
        present = set(lines)
        gone += [dict(r, status="retired", proof="line removed by hand") for (f, raw), r in known.items()
                 if f == rel and r["status"] == "active" and raw not in present and r not in new]
    if new or gone:
        ledger.append(project, *new, *gone)
    return len(new)


def apply(project):
    """Replace overruled adopted lines in place with their successor; drop merged duplicates."""
    rulings = ledger.load(project)
    env = env_values(project)
    snaps = []
    for r in list(rulings.values()):
        if r.get("origin") != "adopted" or r.get("replaced") or r["status"] not in ("overruled", "retired"):
            continue
        if r["status"] == "retired" and not r.get("merged"):
            continue
        target = os.path.join(project, r["file"])
        text = ledger.read(target)
        lines = text.splitlines(keepends=True)
        idx = next((i for i, l in enumerate(lines) if scrub(l.rstrip("\n"), env) == r["line_text"]), None)
        rep = rulings.get(r.get("overruled_by") or "")
        if idx is not None:
            if rep and rep["status"] == "active" and not rep.get("origin") and not r.get("merged"):
                prefix = BULLET.match(r["line_text"]).group(1) if BULLET.match(r["line_text"]) else "- "
                new_line = prefix + render.line(rep)[2:]
                lines[idx] = new_line + "\n"
                rep = dict(rep, origin="adopted", file=r["file"], line_text=new_line)
                rulings[rep["id"]] = rep
                snaps.append(rep)
            else:
                del lines[idx]
            render.write_if_changed(target, "".join(lines))
        r = dict(r, replaced=True)
        rulings[r["id"]] = r
        snaps.append(r)
    if snaps:
        ledger.append(project, *snaps)
    return len(snaps)
