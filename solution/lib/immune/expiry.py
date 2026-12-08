"""End rulings whose condition is met, and catch ones the code has moved away from.

expires.type: never | date-passed (arg YYYY-MM-DD) | branch-merged (arg branch) |
tag-exists (arg tag) | file-deleted (arg path). Checked with git and the file system.
Anchors (paths, package scripts, make targets named in backticks) must still exist; when one is
gone, a replacement is proposed: the same ruling with the renamed thing swapped in, overruling the
old one, so no contradicting line is ever added.

The swap covers everything the ruling holds, not only its text: the scope (path globs, tool phrases)
and the guard would otherwise keep naming the old path, and the rule would stop being brought up or
enforced where the code now lives. A path that only the scope names (`--paths 'src/billing/**'`) is
followed too, when git shows one clear rename for it; if not, the ruling is left as it is.
"""
import difflib
import hashlib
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


def renamed_path(project, old, cache=None):
    """Where git says `old` went, or None. A file: its newest rename. A folder: where the newest commit
    that moved files out of it put them, if they went to one place that exists now."""
    cache = {} if cache is None else cache
    if "log" not in cache:
        cache["log"] = git(project, "log", "--diff-filter=R", "-M", "--name-status", "--format=@%h")[1]
    kept, lone = [], []  # folders the files went to: under their own names, or renamed on the way
    for line in cache["log"].splitlines():
        if line.startswith("@"):
            if kept or lone:
                break  # only the newest commit that moved it
            continue
        parts = line.split("\t")
        if len(parts) != 3:
            continue
        if parts[1] == old:
            return parts[2]
        if parts[1].startswith(old + "/"):
            rest = parts[1][len(old):]  # "/sub/x.py": the same tail under another folder means the folder moved
            if parts[2].endswith(rest):
                kept.append(parts[2][:-len(rest)])
            elif rest.count("/") == 1:
                lone.append(os.path.dirname(parts[2]))
    # Files that kept their names say where the folder went. Git pairs an empty `__init__.py` with any
    # other empty file, so a file that also changed its name counts only when it is the one that moved.
    went = set(kept) if kept else set(lone) if len(lone) == 1 else set()
    new = went.pop() if len(went) == 1 else None
    return new if new and os.path.isdir(os.path.join(project, new)) else None


def missing(project, anchor, cache=None):
    """None if the anchor still holds; else (old, replacement or None)."""
    kind, value = anchor["type"], anchor["value"]
    if kind == "path":
        if os.path.exists(os.path.join(project, value)):
            return None
        return value, renamed_path(project, value, cache)
    names = scripts(project) if kind == "script" else make_targets(project)
    if names is None or value in names:
        return None
    close = difflib.get_close_matches(value, names, n=1, cutoff=0.6)
    return value, close[0] if close else None


def live_anchors(project, text):
    """Anchors named in text that exist now; only those can later go stale."""
    return [a for a in sense.anchors(text) if not missing(project, a)]


def swap(s, kind, old, new):
    """s with a renamed thing swapped in, only where it stands as that thing: a path, a `make` target or
    a package script. `make check` -> `make verify` leaves "before you check in" alone."""
    if kind == "path":
        return re.sub(r"(?<![\w.-])(?<![\w-]/)" + re.escape(old) + r"(?![\w-])(?!\.\w)", lambda m: new, s)
    lead = r"\bmake\s+(?:-\S+\s+)*" if kind == "make" else r"\b(?:npm|pnpm|yarn|bun)\s+(?:run\s+)?"
    return re.sub("(" + lead + ")" + re.escape(old) + r"(?![\w:-])(?!\.\w)", lambda m: m.group(1) + new, s)


def scope_paths(scope):
    """The literal paths a scope names: the fixed start of each path glob (`src/billing/**` -> `src/billing`)
    and the path-like words of its tool phrases (`bash scripts/deploy.sh` -> `scripts/deploy.sh`)."""
    out = []
    for glob in scope.get("paths") or []:
        glob = glob.strip().removeprefix("./")
        fixed = re.split(r"[*?\[{]", glob, maxsplit=1)[0]
        out.append((fixed if fixed == glob else fixed[:fixed.rfind("/") + 1]).rstrip("/"))
    for phrase in scope.get("tools") or []:
        out += [w.removeprefix("./").rstrip("/") for w in sense.words(phrase)
                if "/" in w and not w.startswith("-") and not any(c in w for c in "*?[]{}$<>")]
    return [p for p in dict.fromkeys(out) if p]


def moved(r, moves):
    """(text, scope, guard) of ruling r after the moves [(kind, old, new)]."""
    text, scope, guard = r["text"], {k: list(v) for k, v in r["scope"].items()}, r.get("guard")
    guard = dict(guard) if guard else guard
    derived = bool(guard) and guard.get("blocks") and guard.get("pattern") == sense.phrase_pattern(guard["blocks"])
    for kind, old, new in moves:
        text = swap(text, kind, old, new)
        for key in ("paths", "tools"):  # tasks are plain words ("deploy"), never a path or a target
            scope[key] = [swap(v, kind, old, new) for v in scope[key]]
        if not guard:
            continue
        if guard.get("paths"):
            guard["paths"] = [swap(v, kind, old, new) for v in guard["paths"]]
        if derived:  # a pattern given by hand with --guard is not ours to rewrite
            guard["blocks"] = swap(guard["blocks"], kind, old, new)
            guard["pattern"] = sense.phrase_pattern(guard["blocks"])
        if guard.get("alternative"):
            guard["alternative"] = swap(guard["alternative"], kind, old, new)
    return text, scope, guard


def check(project, rulings):
    """Snapshots to append: expired rulings, stale ones, and proposed replacements."""
    out, notes, cache = [], [], {}
    for r in rulings:
        if r["status"] != "active":
            continue
        if met(project, r.get("expires") or {}):
            out.append(dict(r, status="expired"))
            notes.append(f"{r['id']} expired ({r['expires']['type']} {r['expires']['arg']}): {r['text']}")
            continue
        gone = [(a["type"],) + m for a, m in ((a, missing(project, a, cache)) for a in r.get("anchors") or []) if m]
        if any(not new for _, _, new in gone):
            out.append(dict(r, status="stale", proof="missing: " + ", ".join(f"`{o}`" for _, o, _ in gone)))
            notes.append(f"{r['id']} looks stale, " + ", ".join(f"`{o}`" for _, o, _ in gone) +
                         f" no longer exists: {r['text']}. Ask the user what replaces it, then file it with "
                         f"`immune add ... --overrules {r['id']}`. If the code itself shows what replaced it, "
                         f"file that the same way with --who Claude, keeping the rule's reason. Its scope and expiry carry over "
                         f"unless you give new ones.")
            continue
        moves = list(gone)
        if r.get("origin") != "adopted":  # an adopted line's scope is its own file's frontmatter, not ours to move
            for old in scope_paths(r["scope"]):
                if old not in {o for _, o, _ in moves} and not os.path.exists(os.path.join(project, old)):
                    new = renamed_path(project, old, cache)
                    if new:  # no clear rename: the ruling stays as it is
                        moves.append(("path", old, new))
        if not moves:
            continue
        text, scope, guard = moved(r, moves)
        now = {old: new for _, old, new in moves}
        # Its own id, from what it replaces and what changed: a move that only changes the scope leaves the
        # text as it was, and the usual id (text, time, quote) would then be the old ruling's own.
        rid = "r-" + hashlib.sha1(f"{r['id']}|{text}|{json.dumps(scope, sort_keys=True)}".encode()).hexdigest()[:8]
        rep = ledger.new(text, r["why"], r["who"], dict(r["source"]), scope, id=rid,
                         kind=r["kind"], topic=r.get("topic", ""), expires=r.get("expires"),
                         anchors=[dict(a, value=now.get(a["value"], a["value"])) for a in r.get("anchors") or []],
                         guard=guard, overrules=[r["id"]],
                         proof="Immune: " + ", ".join(f"`{o}` is now `{n}`" for o, n in now.items()))
        out += [rep, dict(r, status="overruled", overruled_by=rep["id"])]
        notes.append(f"{r['id']} updated: " + ", ".join(f"`{o}` -> `{n}`" for o, n in now.items()) + f" (now {rep['id']})")
    return out, notes
