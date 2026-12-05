"""End rulings whose condition is met, and catch ones the code has moved away from.

expires.type: never | date-passed (arg YYYY-MM-DD) | branch-merged (arg branch) |
tag-exists (arg tag) | file-deleted (arg path). Checked with git and the file system.
Anchors (paths, package scripts, make targets named in backticks) must still exist; when one is
gone, a replacement is proposed: the same ruling with the renamed thing swapped in, overruling the
old one, so no contradicting line is ever added.
"""
import difflib
import json
import os
import re
import subprocess

from . import ledger, sense

TYPES = ("never", "date-passed", "branch-merged", "tag-exists", "file-deleted")


def parse(spec):
    """'branch-merged:feature/x' -> {"type": ..., "arg": ...}. Raises ValueError on an unknown type."""
    if not spec:
        return {"type": "never", "arg": None}
    kind, _, arg = spec.partition(":")
    kind = {"date": "date-passed", "branch": "branch-merged", "tag": "tag-exists", "file": "file-deleted"}.get(kind, kind)
    if kind not in TYPES or (kind != "never" and not arg):
        raise ValueError(f"--expires must be one of {', '.join(TYPES)} with :<arg>")
    return {"type": kind, "arg": arg or None}


def git(project, *args):
    try:
        res = subprocess.run(["git", "-C", project, *args], capture_output=True, text=True, timeout=5)
        return res.returncode, res.stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return 1, ""


def branch_merged(project, branch):
    code, _ = git(project, "rev-parse", "-q", "--verify", f"refs/heads/{branch}")
    if code == 0:
        targets = ["HEAD"] + [b for b in ("main", "master", "trunk", "develop")
                              if git(project, "rev-parse", "-q", "--verify", f"refs/heads/{b}")[0] == 0]
        current = git(project, "rev-parse", "--abbrev-ref", "HEAD")[1]
        return any(t != branch and not (t == "HEAD" and current == branch) and
                   git(project, "merge-base", "--is-ancestor", f"refs/heads/{branch}", t)[0] == 0 for t in targets)
    # Branch deleted: merged if a merge commit names it.
    _, out = git(project, "log", "--oneline", "-n", "1", "--merges", f"--grep={re.escape(branch)}")
    return bool(out)


def met(project, expires):
    kind, arg = expires.get("type"), expires.get("arg")
    if kind == "date-passed":
        return ledger.now()[:10] >= arg[:10]
    if kind == "branch-merged":
        return branch_merged(project, arg)
    if kind == "tag-exists":
        return git(project, "rev-parse", "-q", "--verify", f"refs/tags/{arg}")[0] == 0
    if kind == "file-deleted":
        return not os.path.exists(os.path.join(project, arg))
    return False


def scripts(project):
    try:
        with open(os.path.join(project, "package.json"), encoding="utf-8") as f:
            return list((json.load(f).get("scripts") or {}).keys())
    except (OSError, ValueError, AttributeError):
        return None


def make_targets(project):
    for name in ("Makefile", "makefile", "GNUmakefile"):
        p = os.path.join(project, name)
        if os.path.exists(p):
            return re.findall(r"^([A-Za-z0-9_.-]+)\s*:(?!=)", ledger.read(p), re.M)
    return None


def renamed_path(project, old):
    _, out = git(project, "log", "--diff-filter=R", "-M", "--name-status", "--format=")
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) == 3 and (parts[1] == old or parts[1].startswith(old + "/")):
            return parts[2] if parts[1] == old else os.path.dirname(parts[2])
    return None


def missing(project, anchor):
    """None if the anchor still holds; else (old, replacement or None)."""
    kind, value = anchor["type"], anchor["value"]
    if kind == "path":
        if os.path.exists(os.path.join(project, value)):
            return None
        return value, renamed_path(project, value)
    names = scripts(project) if kind == "script" else make_targets(project)
    if names is None or value in names:
        return None
    close = difflib.get_close_matches(value, names, n=1, cutoff=0.6)
    return value, close[0] if close else None


def live_anchors(project, text):
    """Anchors named in text that exist now; only those can later go stale."""
    return [a for a in sense.anchors(text) if not missing(project, a)]


def check(project, rulings):
    """Snapshots to append: expired rulings, stale ones, and proposed replacements."""
    out, notes = [], []
    for r in rulings:
        if r["status"] != "active":
            continue
        if met(project, r.get("expires") or {}):
            out.append(dict(r, status="expired"))
            notes.append(f"{r['id']} expired ({r['expires']['type']} {r['expires']['arg']}): {r['text']}")
            continue
        gone = [m for m in (missing(project, a) for a in r.get("anchors") or []) if m]
        if not gone:
            continue
        if all(new for _, new in gone):
            text = r["text"]
            for old, new in gone:
                text = text.replace(old, new)
            rep = ledger.new(text, r["why"], r["who"], dict(r["source"]), dict(r["scope"]),
                             kind=r["kind"], topic=r.get("topic", ""), expires=r.get("expires"),
                             anchors=[dict(a, value=dict(gone).get(a["value"], a["value"])) for a in r["anchors"]],
                             guard=r.get("guard"), overrules=[r["id"]],
                             proof="Immune: " + ", ".join(f"`{o}` is now `{n}`" for o, n in gone))
            out += [rep, dict(r, status="overruled", overruled_by=rep["id"])]
            notes.append(f"{r['id']} updated: " + ", ".join(f"`{o}` -> `{n}`" for o, n in gone) + f" (now {rep['id']})")
        else:
            out.append(dict(r, status="stale", proof="missing: " + ", ".join(f"`{o}`" for o, _ in gone)))
            notes.append(f"{r['id']} looks stale, " + ", ".join(f"`{o}`" for o, _ in gone) +
                         f" no longer exists: {r['text']}. Ask the user what replaces it, then file it with "
                         f"`immune add ... --overrules {r['id']}`.")
    return out, notes
