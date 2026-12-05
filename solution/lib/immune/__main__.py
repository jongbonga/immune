"""immune CLI and hook entry point.

  immune hook <Event>      read the hook's JSON on stdin (called by hooks/hooks.json)
  immune add --text ... --why ... [--who ...] [--paths a,b] [--tasks ...] [--tools ...]
        [--expires branch-merged:<b>|date-passed:<d>|tag-exists:<t>|file-deleted:<p>]
        [--overrules <id or words>] [--topic key] [--guard <regex>] [--alternative <cmd>]
  immune list [--all]      rulings (active, or every one)
  immune retire <id>       stop using a ruling
  immune status            counts by status, and where files are
  immune dream             tidy now: expiry, staleness, overrules, duplicates, render
"""
import argparse
import json
import os
import sys
import traceback

from . import dream, expiry, hooks, ledger, render, sense
from .scrub import env_values, scrub


def hook(name):
    """Hooks fail open: an error is logged (scrubbed) to .immune/errors.log and the session goes on."""
    event = {}
    try:
        event = json.loads(sys.stdin.read() or "{}")
        project = ledger.find_project(event.get("cwd"))
        handler = hooks.HANDLERS.get(name)
        out = handler(project, event.get("session_id") or "none", event) if handler else None
        if out:
            print(json.dumps(out))
    except Exception:
        try:
            project = ledger.find_project(event.get("cwd"))
            os.makedirs(ledger.home(project), exist_ok=True)
            with open(os.path.join(ledger.home(project), "errors.log"), "a", encoding="utf-8") as f:
                f.write(scrub(f"{ledger.now()} {name}\n{traceback.format_exc()}\n", env_values(project)))
        except Exception:
            pass
    return 0


def resolve(project, refs):
    """Ids for --overrules given as ids or as words of the ruling's text."""
    rulings = ledger.load(project)
    out = []
    for ref in refs:
        if ref in rulings:
            out.append(ref)
            continue
        words = dream.norm(ref)
        hits = [r["id"] for r in rulings.values() if r["status"] == "active" and words and words in dream.norm(r["text"])]
        if len(hits) != 1:
            raise ValueError(f"--overrules '{ref}' matches {len(hits)} active rulings; use its id (immune list)")
        out += hits
    return out


def csv(s):
    return [x.strip() for x in (s or "").split(",") if x.strip()]


def main(argv):
    p = argparse.ArgumentParser(prog="immune")
    sub = p.add_subparsers(dest="cmd", required=True)
    h = sub.add_parser("hook")
    h.add_argument("event")
    a = sub.add_parser("add", help="record a ruling")
    a.add_argument("--text", required=True)
    a.add_argument("--why", required=True)
    a.add_argument("--who", default="the user")
    a.add_argument("--quote", help="the words it came from (defaults to --text)")
    a.add_argument("--session", default=os.environ.get("CLAUDE_SESSION_ID", "unknown"))
    a.add_argument("--kind", default="rule", choices=ledger.KINDS)
    a.add_argument("--topic", default="")
    a.add_argument("--paths", default="")
    a.add_argument("--tasks", default="")
    a.add_argument("--tools", default="")
    a.add_argument("--expires", default="")
    a.add_argument("--overrules", action="append", default=[])
    a.add_argument("--guard", help="regex on Bash commands to block (narrow!)")
    a.add_argument("--alternative", help="what to do instead, shown when the guard blocks")
    sub.add_parser("list").add_argument("--all", action="store_true")
    sub.add_parser("retire").add_argument("id")
    sub.add_parser("status")
    sub.add_parser("dream")
    args = p.parse_args(argv)

    if args.cmd == "hook":
        return hook(args.event)
    project = ledger.find_project()
    if args.cmd == "add":
        scope = {"paths": csv(args.paths), "tasks": csv(args.tasks), "tools": csv(args.tools)}
        try:
            guard = {"tools": ["Bash"], "pattern": args.guard, "blocks": args.guard,
                     "alternative": args.alternative} if args.guard else sense.derive_guard(args.text, scope)
            pair = sense.choice(args.text)
            r = ledger.new(args.text, args.why, args.who, {"session": args.session, "quote": args.quote or args.text},
                           scope, kind=args.kind, topic=args.topic or (":".join(pair) if pair else ""),
                           expires=expiry.parse(args.expires), anchors=expiry.live_anchors(project, args.text), guard=guard,
                           overrules=resolve(project, [o for v in args.overrules for o in csv(v) or [v]]))
            r = ledger.append(project, r)
        except ValueError as e:
            print(f"immune: {e}", file=sys.stderr)
            return 1
        dream.dream(project)
        r = ledger.load(project)[r["id"]]
        if r["status"] == "retired":
            print(f"immune: already kept as {r['overruled_by']}, nothing new added")
        else:
            gone = [o["id"] for o in ledger.load(project).values() if o.get("overruled_by") == r["id"]
                    and o["status"] == "overruled"]
            print(f"immune: kept {r['id']}: {render.line(r)[2:]}" + (f" (replaces {', '.join(gone)})" if gone else ""))
    elif args.cmd == "list":
        for r in render.order(r for r in ledger.load(project).values() if args.all or r["status"] == "active"):
            print(render.line(r) + ("" if r["status"] == "active" else f" [{r['status']}]"))
    elif args.cmd == "retire":
        if not ledger.update(project, args.id, status="retired"):
            print(f"immune: no ruling {args.id}", file=sys.stderr)
            return 1
        dream.dream(project)
        print(f"immune: retired {args.id}")
    elif args.cmd == "status":
        counts = {}
        for r in ledger.load(project).values():
            counts[r["status"]] = counts.get(r["status"], 0) + 1
        print("immune: " + (", ".join(f"{n} {s}" for s, n in sorted(counts.items())) or "no rulings yet"))
        print(f"ledger: {ledger.path(project)}")
    elif args.cmd == "dream":
        for note in dream.dream(project, adopt_first=True):
            print("immune: " + note)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
