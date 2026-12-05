"""immune CLI and hook entry point.

  immune hook <Event>      read the hook's JSON on stdin (called by hooks/hooks.json)
  immune add --text ... --why ... [--who ...] [--paths a,b] [--tasks ...] [--tools ...]
  immune list              active rulings
  immune status            counts by status, and where files are
  immune dream             tidy the ledger (not built yet)
"""
import argparse
import json
import os
import sys
import traceback

from . import ledger, render
from .scrub import env_values, scrub


def project_dir(event=None):
    return os.environ.get("CLAUDE_PROJECT_DIR") or (event or {}).get("cwd") or os.getcwd()


def hook(name):
    """Hooks fail open: an error is logged (scrubbed) to .immune/errors.log and the session goes on."""
    event = {}
    try:
        event = json.loads(sys.stdin.read() or "{}")
        project = project_dir(event)
        if name == "SessionStart":
            render.render(project)  # catch-up: SessionEnd may have been cut off
        # TODO sense / scope / guard / expiry / dream per event (see their modules).
    except Exception:
        try:
            project = project_dir(event)
            os.makedirs(ledger.home(project), exist_ok=True)
            with open(os.path.join(ledger.home(project), "errors.log"), "a", encoding="utf-8") as f:
                f.write(scrub(f"{ledger.now()} {name}\n{traceback.format_exc()}\n", env_values(project)))
        except Exception:
            pass
    return 0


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
    a.add_argument("--session", default=os.environ.get("CLAUDE_SESSION_ID", "cli"))
    a.add_argument("--kind", default="rule", choices=ledger.KINDS)
    a.add_argument("--topic", default="")
    a.add_argument("--paths", default="")
    a.add_argument("--tasks", default="")
    a.add_argument("--tools", default="")
    sub.add_parser("list")
    sub.add_parser("status")
    sub.add_parser("dream")
    args = p.parse_args(argv)

    if args.cmd == "hook":
        return hook(args.event)
    project = project_dir()
    if args.cmd == "add":
        r = ledger.new(args.text, args.why, args.who,
                       {"session": args.session, "quote": args.quote or args.text},
                       {"paths": csv(args.paths), "tasks": csv(args.tasks), "tools": csv(args.tools)},
                       kind=args.kind, topic=args.topic)
        try:
            r = ledger.append(project, r)
        except ValueError as e:
            print(f"immune: {e}", file=sys.stderr)
            return 1
        render.render(project)
        print(f"immune: kept {r['id']}: {render.line(r)[2:]}")
    elif args.cmd == "list":
        for r in render.order(r for r in ledger.load(project).values() if r["status"] == "active"):
            print(render.line(r))
    elif args.cmd == "status":
        counts = {}
        for r in ledger.load(project).values():
            counts[r["status"]] = counts.get(r["status"], 0) + 1
        print("immune: " + (", ".join(f"{n} {s}" for s, n in sorted(counts.items())) or "no rulings yet"))
        print(f"ledger: {ledger.path(project)}")
    elif args.cmd == "dream":
        print("immune: dream is not built yet")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
