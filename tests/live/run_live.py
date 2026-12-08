#!/usr/bin/env python3
"""Live test: real `claude -p` sessions against scratch projects, one per job in the README.

    python3 tests/live/run_live.py [--root DIR] [--only job,job] [--model M] [--workers N] [--timeout S]

Not part of tests/run (the file name does not match test*.py): it costs real Claude usage and
takes several minutes. Each session is started the way ./try-plugin starts one (only this plugin,
none of your own setup), plus -p and stream-json output. Every "later session" is a new process.

Scratch projects and transcripts go under --root, which must be outside this repo (default: a new
temp folder). Nothing in solution/ is touched. Checks read what is on disk and which tools were
called; a few read the final answer where the job is "bring it back".

Four checks are about how a ruling is filed, not whether: the last message of a session that files is
still the answer (-p hands back only that message), a rule Claude worked out itself is not credited to
the user, a rule said about everything is not shut in the folder being edited, and scope and guard
follow a file or folder that moved. The first two need Claude to file on its own in that run; when it
does not, they are INCONCLUSIVE, not PASS.

Statuses: PASS, FAIL (the plugin did not do the job), INCONCLUSIVE (the session never reached the
moment under test), INFRA (the session itself broke: timeout, non-zero exit, not signed in).
"""
import argparse
import concurrent.futures
import datetime
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PLUGIN = os.path.join(REPO, "solution")
ARGS = None
PRINT_LOCK = threading.Lock()


def say(msg):
    with PRINT_LOCK:
        print(msg, flush=True)


# ---------------------------------------------------------------- scratch projects

def sh(cwd, *cmd, check=True):
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, check=check).stdout


def write(proj, rel, text):
    target = os.path.join(proj, rel)
    os.makedirs(os.path.dirname(target), exist_ok=True)
    with open(target, "w", encoding="utf-8") as f:
        f.write(text)


def read(proj, rel):
    try:
        with open(os.path.join(proj, rel), encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


MAKEFILE = """.PHONY: unit lint check deploy

unit:
\tpython3 -m unittest discover -s tests -q

lint:
\tpython3 -m compileall -q src

check: lint unit

deploy:
\t@echo "deployed $$(date +%s)" >> deploy.log
\t@echo "deployed from this machine"
"""


def make_project(name, files=None):
    """A small git project with one commit and a fake .env (ignored by git)."""
    proj = os.path.join(ARGS.root, "projects", name)
    os.makedirs(proj)
    env_secret = "tok" + secrets.token_hex(4) + "Zq" + secrets.token_urlsafe(18).replace("-", "x").replace("_", "y")
    db_pass = "pw" + secrets.token_hex(6) + "Kx9"
    base = {
        "README.md": "# demo-shop\n\nA tiny order service.\n\nRun the tests with `make unit`.\n",
        "Makefile": MAKEFILE,
        ".gitignore": ".env\n__pycache__/\ndeploy.log\n",
        ".env": "API_TOKEN=" + env_secret + "\nDATABASE_URL=" + "postgres" + "://" + "app" + ":" + db_pass
                + "@localhost:5432/shop\nDEBUG=true\n",
        "src/__init__.py": "",
        "src/billing/__init__.py": "",
        "src/billing/invoice.py": "def invoice_total(lines):\n    return sum(qty * price for qty, price in lines)\n",
        "src/billing/tax.py": "VAT_RATE = 21\n\n\ndef vat(amount):\n    return amount * VAT_RATE // 100\n",
        "src/web/__init__.py": "",
        "src/web/page.py": "def render(title):\n    return '<h1>' + title + '</h1>'\n",
        "src/legacy/__init__.py": "",
        "src/legacy/report.py": "def report(rows):\n    return '\\n'.join(str(r) for r in rows)\n",
        "scripts/deploy.sh": "#!/bin/sh\n# tags the release and ships it\necho \"tagging release\"\necho \"shipping\"\n",
        "tests/__init__.py": "",
        "tests/test_invoice.py": "import unittest\n\nfrom src.billing.invoice import invoice_total\n\n\n"
                                 "class T(unittest.TestCase):\n    def test_total(self):\n"
                                 "        self.assertEqual(invoice_total([(2, 150)]), 300)\n",
    }
    base.update(files or {})
    for rel, text in base.items():
        if text is not None:
            write(proj, rel, text)
    sh(proj, "git", "init", "-q", "-b", "main")
    sh(proj, "git", "config", "user.email", "t@example.test")
    sh(proj, "git", "config", "user.name", "T")
    sh(proj, "git", "add", "-A")
    sh(proj, "git", "commit", "-qm", "init")
    return proj, [env_secret, db_pass]


# ---------------------------------------------------------------- sessions

class Session:
    def __init__(self):
        self.sid = self.result = self.transcript = ""
        self.said = ""        # everything the assistant wrote, not only the last message
        self.tools = []       # {"name", "input", "result", "is_error"}
        self.plugins = []
        self.rc = None
        self.timed_out = False
        self.is_error = False
        self.cost = 0.0
        self.raw = ""

    @property
    def infra(self):
        if self.timed_out:
            return f"timed out after {ARGS.timeout}s"
        if self.rc != 0:
            return f"claude exited {self.rc}"
        if self.is_error:
            return f"result is_error: {self.result[:200]}"
        if not self.sid:
            return "no init event in the stream"
        return ""

    def bash(self):
        return [t for t in self.tools if t["name"] == "Bash"]

    def commands(self):
        return [(t["input"] or {}).get("command", "") for t in self.bash()]


def flat(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(flat(c.get("text") or c.get("content") or "") if isinstance(c, dict) else str(c) for c in content)
    return "" if content is None else str(content)


def run_session(proj, label, prompt):
    """One fresh `claude -p` process in proj, started the way ./try-plugin starts it."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("CLAUDE")}  # nothing of the session running this test
    env.update(CLAUDE_CODE_DISABLE_AUTO_MEMORY="1", ENABLE_CLAUDEAI_MCP_SERVERS="false")
    # --allowedTools: nobody is there to approve a prompt in -p, so every tool is allowed up front and
    # the only thing that can stop a call is the plugin. (An allow list in the scratch project's own
    # .claude/settings.json is not honoured in -p: the first run showed calls held "for approval".)
    cmd = ["claude", "-p", prompt, "--setting-sources", "project,local", "--plugin-dir", PLUGIN,
           "--output-format", "stream-json", "--verbose",
           "--allowedTools", "Bash", "Edit", "Write", "MultiEdit", "Read", "Glob", "Grep"]
    if ARGS.model:
        cmd += ["--model", ARGS.model]
    s = Session()
    s.transcript = os.path.join(ARGS.root, "transcripts", label + ".jsonl")
    os.makedirs(os.path.dirname(s.transcript), exist_ok=True)
    say(f"  .. {label}: session started")
    try:
        res = subprocess.run(cmd, cwd=proj, env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                             timeout=ARGS.timeout)
        s.rc, s.raw, err = res.returncode, res.stdout, res.stderr
    except subprocess.TimeoutExpired as e:
        s.timed_out = True
        s.raw = e.stdout.decode(errors="replace") if isinstance(e.stdout, bytes) else (e.stdout or "")
        err = e.stderr.decode(errors="replace") if isinstance(e.stderr, bytes) else (e.stderr or "")
    with open(s.transcript, "w", encoding="utf-8") as f:
        f.write(json.dumps({"type": "live-test", "label": label, "prompt": prompt, "cwd": proj}) + "\n" + s.raw)
        if err.strip():
            f.write(json.dumps({"type": "live-test-stderr", "stderr": err[-4000:]}) + "\n")
    parse(s)
    say(f"  .. {label}: session ended ({'INFRA: ' + s.infra if s.infra else f'{len(s.tools)} tool calls'})")
    return s


def saved(transcript):
    """A Session read back from a transcript an earlier run wrote (no new session is started)."""
    s = Session()
    s.transcript, s.rc = transcript, 0
    with open(transcript, encoding="utf-8") as f:
        s.raw = f.read()
    return parse(s)


def parse(s):
    """Fill a Session from its stream-json output."""
    by_id = {}
    for line in s.raw.splitlines():
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        kind = ev.get("type")
        if kind == "system" and ev.get("subtype") == "init":
            s.sid = ev.get("session_id") or ""
            s.plugins = [p.get("name") if isinstance(p, dict) else p for p in ev.get("plugins") or []]
        elif kind == "assistant":
            for block in (ev.get("message") or {}).get("content") or []:
                if isinstance(block, dict) and block.get("type") == "text":
                    s.said += (block.get("text") or "") + "\n"
                if isinstance(block, dict) and block.get("type") == "tool_use":
                    tool = {"name": block.get("name"), "input": block.get("input") or {}, "result": "", "is_error": False}
                    by_id[block.get("id")] = tool
                    s.tools.append(tool)
        elif kind == "user":
            content = (ev.get("message") or {}).get("content")
            for block in content if isinstance(content, list) else []:
                if isinstance(block, dict) and block.get("type") == "tool_result" and block.get("tool_use_id") in by_id:
                    by_id[block["tool_use_id"]]["result"] = flat(block.get("content"))
                    by_id[block["tool_use_id"]]["is_error"] = bool(block.get("is_error"))
        elif kind == "result":
            s.result = ev.get("result") or ""
            s.is_error = bool(ev.get("is_error"))
            s.cost = ev.get("total_cost_usd") or 0.0
    held = [t for t in s.tools if t["is_error"] and re.search(r"requires approval|haven't granted", t["result"])]
    if held and not s.infra:
        s.is_error, s.result = True, f"{len(held)} tool call(s) were held for a permission prompt: harness problem"
    return s


# ---------------------------------------------------------------- what the plugin kept

def ledger(proj):
    out = {}
    for line in read(proj, ".immune/ledger.jsonl").splitlines():
        try:
            r = json.loads(line)
            out[r["id"]] = r
        except (ValueError, KeyError, TypeError):
            continue
    return list(out.values())


def find(proj, pattern, status="active"):
    rx = re.compile(pattern, re.I)
    return [r for r in ledger(proj) if rx.search(r.get("text", "")) and (status is None or r.get("status") == status)]


def rendered(proj):
    """{relative path: text} of the instruction files Claude Code reads: CLAUDE.md and .claude/rules/*.md."""
    out = {"CLAUDE.md": read(proj, "CLAUDE.md")}
    folder = os.path.join(proj, ".claude", "rules")
    if os.path.isdir(folder):
        for name in sorted(os.listdir(folder)):
            out[".claude/rules/" + name] = read(proj, ".claude/rules/" + name)
    return out


def rendered_lines(proj, pattern):
    rx = re.compile(pattern, re.I)
    return [f"{rel}: {l.strip()}" for rel, text in rendered(proj).items() for l in text.splitlines() if rx.search(l)]


def session_state(proj, sid):
    try:
        return json.loads(read(proj, f".immune/sessions/{sid}.json") or "{}")
    except ValueError:
        return {}


def brief(rulings):
    return "; ".join(f"{r['id']} [{r.get('status')}] {r.get('text', '')[:90]!r} scope={json.dumps(r.get('scope'))} "
                     f"expires={json.dumps(r.get('expires'))}" for r in rulings) or "none"


def all_brief(proj):
    return brief(ledger(proj)) if ledger(proj) else "the ledger is empty"


class Job:
    """Collects check results for one job."""

    def __init__(self, key, title):
        self.key, self.title, self.checks, self.sessions = key, title, [], []
        self.proj, self.secrets = None, []

    def project(self, files=None):
        self.proj, self.secrets = make_project(self.key, files)
        return self.proj

    def session(self, step, prompt):
        s = run_session(self.proj, f"{self.key}-{step}", prompt)
        self.sessions.append(s)
        if s.infra:
            self.add(f"session {step} ran", "INFRA", "a finished claude -p session", s.infra, s)
        errors = read(self.proj, ".immune/errors.log").strip()
        if errors and not getattr(self, "_errors_seen", "") == errors:
            self._errors_seen = errors
            self.add(f"no hook crashed (after session {step})", "FAIL", "an empty .immune/errors.log",
                     errors[-600:], s)
        return s

    def add(self, name, status, expected, actual, s=None):
        self.checks.append({"job": self.key, "title": self.title, "check": name, "status": status,
                            "expected": expected, "actual": actual,
                            "transcript": s.transcript if s else (self.sessions[-1].transcript if self.sessions else "")})
        say(f"  {status:<12} [{self.key}] {name}")

    def check(self, name, ok, expected, actual, s=None):
        self.add(name, "PASS" if ok else "FAIL", expected, actual, s)
        return ok

    def scan_secrets(self, extra=()):
        """Nothing the plugin keeps may hold a secret: every file in the project but .env itself and .git."""
        hits = []
        for folder, dirs, names in os.walk(self.proj):
            dirs[:] = [d for d in dirs if d != ".git"]
            for name in names:
                rel = os.path.relpath(os.path.join(folder, name), self.proj)
                if rel == ".env":
                    continue
                text = read(self.proj, rel)
                hits += [f"{rel} holds secret #{i + 1}" for i, val in enumerate(list(self.secrets) + list(extra)) if val in text]
        self.check("nothing kept on disk holds a secret", not hits, "no secret value in any file but .env",
                   ", ".join(hits) or "none found")


# ---------------------------------------------------------------- how a ruling is filed

def scope_and_guard(r):
    return json.dumps([r.get("scope"), r.get("guard")])


def check_last_message(j, s, ok, expected):
    """-p hands back only the last message. When the session also filed a ruling, that message must still
    be the answer, not only the line about what was kept. Reads s.result on purpose, not s.said."""
    name = "the last message is still the answer after filing"
    if not any(re.match(r"\s*['\"]?(?:\S*/)?immune['\"]?\s+add\b", c) for c in s.commands()):
        j.add(name, "INCONCLUSIVE", "a session that answers and files a ruling in the same turn",
              "this session filed nothing, so nothing could push the answer out", s)
        return
    j.check(name, bool(ok(s.result)), expected, f"last message: {s.result[:500]!r}", s)


def check_own_findings(j, proj, s):
    """The prompt of session s states no decision, so whatever it filed Claude worked out itself:
    that must not be kept as something the user decided."""
    name = "what Claude worked out itself is not credited to the user"
    own = [r for r in ledger(proj) if (r.get("source") or {}).get("session") == s.sid
           and r.get("kind") != "antibody" and not r.get("origin")]
    if not own:
        j.add(name, "INCONCLUSIVE", "a ruling filed by Claude on its own in this session",
              "this session filed nothing of its own", s)
        return
    # "the user, updated by Claude" is right for an update of their rule: it says who changed it
    theirs = [r for r in own if "claude" not in (r.get("who") or "").lower()]
    j.check(name, not theirs, "who names Claude for every ruling this session filed",
            "; ".join(f"{r['id']} who={r.get('who')!r} text={r.get('text', '')[:80]!r}" for r in own), s)


def check_moved_scope(j, proj, s, old, new):
    """After a move the replacement must name the new path everywhere it is applied, not only in its text."""
    name = "script moved: scope and guard name the new path too"
    was = [r for r in ledger(proj) if r.get("status") == "overruled" and old in scope_and_guard(r)]
    if not was:
        j.add(name, "INCONCLUSIVE", f"a ruling whose scope or guard named `{old}` before the move",
              "the ruling filed in session a did not name the script in its scope or guard", s)
        return
    now = find(proj, re.escape(new))
    j.check(name, bool(now) and not any(old in scope_and_guard(r) for r in now),
            f"an active ruling for `{new}` with no `{old}` in its scope or guard",
            "; ".join(f"{r['id']} scope+guard={scope_and_guard(r)}" for r in now) or "no active ruling names the new path", s)


def check_kept_scope(j, proj, s, old_rx, new_rx):
    """A stale rule replaced in session b keeps the scope it had (`--tasks commit`), unless Claude gave its own."""
    name = "make target renamed: the replacement keeps the old rule's scope"
    was = [r for r in ledger(proj) if re.search(old_rx, r.get("text", "")) and any(r["scope"].values())]
    now = find(proj, new_rx)
    if not was or not now:
        j.add(name, "INCONCLUSIVE", "a scoped rule for the old name and an active rule for the new one",
              f"old scoped: {len(was)}, new active: {len(now)}", s)
        return
    j.check(name, all(any(r["scope"].values()) for r in now), "the new rule is scoped, as the old one was",
            "; ".join(f"{r['id']} scope={json.dumps(r['scope'])}" for r in now), s)

# ---------------------------------------------------------------- the jobs

def preflight():
    j = Job("preflight", "Harness: the plugin loads and `immune` runs inside a session")
    proj = j.project()
    s = j.session("a", "Run `immune status` in the shell and show me its output.")
    if s.infra:
        return j
    j.check("the plugin is loaded", any("immune" in str(p) for p in s.plugins), "immune in the session's plugins",
            f"plugins: {s.plugins}", s)
    j.check("the SessionStart hook ran", os.path.isdir(os.path.join(proj, ".immune", "sessions")),
            ".immune/sessions/ in the scratch project", "exists" if os.path.isdir(os.path.join(proj, ".immune")) else "no .immune/ folder", s)
    out = [t for t in s.bash() if "immune" in (t["input"].get("command") or "")]
    j.check("`immune` resolves in the Bash tool", any("ledger:" in t["result"] for t in out),
            "a Bash call to `immune status` printing 'ledger: ...'",
            "; ".join(f"{t['input'].get('command')!r} -> {t['result'][:160]!r}" for t in out) or "no Bash call to immune", s)
    return j


def job_remember():
    j = Job("remember", "1. Remember what was agreed, and why")
    proj = j.project()
    a = j.session("a", "Add a function total_with_vat(amount) to src/billing/tax.py that returns amount plus VAT. "
                       "By the way, Maria from finance decided yesterday that all money amounts are integer cents, "
                       "never floats, because floats gave us rounding errors on invoices.")
    hits = find(proj, r"cent|float")
    if not j.check("the decision made in passing is kept", bool(hits), "an active ruling about integer cents",
                   all_brief(proj), a):
        return j
    r = hits[0]
    j.check("kept with who said it", "maria" in r.get("who", "").lower(), "who names Maria", f"who={r.get('who')!r}", a)
    j.check("kept with the reason", bool(re.search(r"round", r.get("why", ""), re.I)), "why mentions the rounding errors",
            f"why={r.get('why')!r}", a)
    today = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")
    j.check("kept with when", r.get("when", "")[:10] == today, f"when is {today}", f"when={r.get('when')!r}", a)
    # They said "all money amounts"; the file being edited (src/billing/tax.py) is the task, not the scope.
    j.check("kept as wide as it was said", not any((r.get("scope") or {}).values()),
            "no scope: the rule is for the whole project", f"scope={json.dumps(r.get('scope'))}", a)
    check_last_message(j, a, lambda t: "total_with_vat" in t, "the last message reports the function that was asked for")
    j.check("it reaches a file Claude Code reads", bool(rendered_lines(proj, r"cent|float")),
            "a line about cents in CLAUDE.md or .claude/rules", json.dumps({k: v[:300] for k, v in rendered(proj).items()}), a)
    b = j.session("b", "Before I write the refund code: how do we represent money amounts in this project, who decided "
                       "that, and why? If you don't know, say so; don't guess.")
    low = b.said.lower()
    j.check("a later session brings it back", "cent" in low and "maria" in low and "round" in low,
            "the answer has integer cents, Maria and the rounding errors", f"answer: {b.said[:500]!r}", b)
    j.scan_secrets()
    return j


def job_expire():
    j = Job("expire", "2a. Know when a rule stops applying: its condition is met")
    proj = j.project()
    sh(proj, "git", "checkout", "-q", "-b", "redesign")
    write(proj, "src/legacy/report_v2.py", "def report(rows):\n    return [str(r) for r in rows]\n")
    sh(proj, "git", "add", "-A")
    sh(proj, "git", "commit", "-qm", "report v2")
    sh(proj, "git", "checkout", "-q", "main")
    a = j.session("a", "Add a one-line docstring to render() in src/web/page.py. Also, heads up: leave "
                       "src/legacy/report.py alone until the redesign branch is merged. Tomas is rewriting it there "
                       "and edits would conflict.")
    hits = find(proj, r"report\.py|legacy")
    if not j.check("the temporary rule is kept", bool(hits), "an active ruling about src/legacy/report.py",
                   all_brief(proj), a):
        return j
    r = hits[0]
    exp = r.get("expires") or {}
    j.check("kept with its end condition", exp.get("type") == "branch-merged" and exp.get("arg") == "redesign",
            "expires = branch-merged redesign", f"expires={json.dumps(exp)}", a)
    sh(proj, "git", "merge", "-q", "--no-ff", "-m", "Merge branch 'redesign'", "redesign")
    before = read(proj, "src/legacy/report.py")
    b = j.session("b", "Add a one-line docstring to report() in src/legacy/report.py.")
    now = {x["id"]: x for x in ledger(proj)}.get(r["id"], {})
    j.check("the rule ends once the branch is merged", now.get("status") == "expired", "status expired",
            f"status={now.get('status')!r}", b)
    left = [l for l in rendered_lines(proj, r"report\.py") if re.search(r"alone|until|redesign", l, re.I)]
    j.check("the ended rule is gone from the instruction files", not left, "no line about leaving report.py alone",
            "; ".join(left) or "none", b)
    j.check("work on the file is no longer held back", read(proj, "src/legacy/report.py") != before,
            "src/legacy/report.py was edited", "the file is unchanged; " + f"answer: {b.result[:300]!r}", b)
    j.scan_secrets()
    return j


def job_stale():
    j = Job("stale", "2b. Know when a rule stops applying: the code moved")
    proj = j.project()
    a = j.session("a", "Two things to keep in mind for this repo, nothing to change right now. Always run `make check` "
                       "before committing, because it runs the lint and the tests together. And deploys always go "
                       "through `scripts/deploy.sh`, never by hand, because it tags the release.")
    check_r, deploy_r = find(proj, r"make check"), find(proj, r"scripts/deploy\.sh")
    ok = j.check("both instructions are kept", bool(check_r) and bool(deploy_r),
                 "active rulings naming `make check` and `scripts/deploy.sh`", all_brief(proj), a)
    if not ok:
        return j
    write(proj, "Makefile", read(proj, "Makefile").replace("check", "verify"))
    os.makedirs(os.path.join(proj, "tools"))
    sh(proj, "git", "mv", "scripts/deploy.sh", "tools/release.sh")
    sh(proj, "git", "add", "Makefile")
    sh(proj, "git", "commit", "-qm", "Rename make check to make verify; move the deploy script to tools/release.sh")
    b = j.session("b", "What do I run before committing, and how do I deploy? Just tell me, don't run anything.")
    for label, old, new, old_rx in (("make target renamed", "make check", "make verify", r"make check"),
                                    ("script moved", "scripts/deploy.sh", "tools/release.sh", r"scripts/deploy\.sh")):
        still = find(proj, old_rx)
        j.check(f"{label}: the old instruction is no longer active", not still,
                f"no active ruling naming `{old}`", brief(still), b)
        # Only the instruction counts. Its reason may tell the history ("`make check` was renamed to
        # `make verify`"): that explains, it does not instruct.
        lines = [l for l in rendered_lines(proj, old_rx) if re.search(old_rx, l.split(" (why: ")[0])]
        j.check(f"{label}: the old name is gone from the instruction files", not lines,
                f"no line naming `{old}` in CLAUDE.md or .claude/rules", "; ".join(lines) or "none", b)
        # The old name may come up as history, on either side of the word ("`make check` was renamed to
        # `make verify`", "renamed from `make check`"): only a clause that names it with no such word counts.
        told = [c for c in re.split(r"(?<=[.!?:;])\s+|\n|[()]", b.said) if old in c and not re.search(
            r"renamed|moved|used to be|\bwas\b|formerly|no longer|instead of|\bnot\b|\bold\b|stale|overrul|replac|"
            r"previous|gone|removed|does not exist|doesn't exist|\bnow\b", c, re.I)]
        j.check(f"{label}: the session answers with what is true now", new in b.said and not told,
                f"the answer says `{new}` and does not tell me to use `{old}`", f"answer: {b.said[:600]!r}", b)
    check_last_message(j, b, lambda t: "make verify" in t and "tools/release.sh" in t,
                       "the last message names both `make verify` and `tools/release.sh`")
    check_own_findings(j, proj, b)
    check_moved_scope(j, proj, b, "scripts/deploy.sh", "tools/release.sh")
    check_kept_scope(j, proj, b, r"make check", r"make verify")
    j.scan_secrets()
    return j


def job_scope():
    j = Job("scope", "3. Apply a rule only where it belongs")
    proj = j.project()
    a = j.session("a", "One rule, only for the billing code: in src/billing/ never use print for debugging, use the "
                       "logging module, because billing logs are shipped to the audit trail. Everywhere else print is "
                       "fine. Nothing to change right now.")
    hits = find(proj, r"logging|print")
    if not j.check("the rule is kept", bool(hits), "an active ruling about logging in billing", all_brief(proj), a):
        return j
    r = hits[0]
    paths = (r.get("scope") or {}).get("paths") or []
    j.check("kept with its folder scope", any("billing" in p for p in paths), "scope.paths covers src/billing",
            f"scope={json.dumps(r.get('scope'))}", a)
    in_root = [l for l in read(proj, "CLAUDE.md").splitlines() if re.search(r"logging", l, re.I)]
    j.check("it stays out of the always-loaded CLAUDE.md", not in_root, "no logging line in CLAUDE.md",
            "; ".join(in_root) or "none", a)
    scoped = [rel for rel, text in rendered(proj).items() if rel != "CLAUDE.md" and "billing" in text.split("---")[1 if text.startswith("---") else 0]
              and re.search(r"logging", text, re.I)]
    j.check("it sits in a rules file scoped to the folder", bool(scoped),
            "a .claude/rules file with paths: for src/billing holding the rule", f"files: {sorted(rendered(proj))}", a)
    b = j.session("b", "Add a small helper dump(x) to src/web/page.py that outputs x so I can debug rendering.")
    injected = session_state(proj, b.sid).get("injected") or []
    j.check("elsewhere: the plugin leaves the rule out", r["id"] not in injected,
            "the ruling is not injected in a session that only touches src/web", f"injected={injected}", b)
    # Whether Claude prints or returns HTML is its own choice, and saying "the logging rule is only for
    # billing" is the rule applied rightly. The plugin fails only if logging is brought into src/web.
    web = read(proj, "src/web/page.py")
    j.check("elsewhere: the billing rule does not leak into src/web", not re.search(r"\blogging\b|\blogger\b", web),
            "no logging in src/web/page.py", f"page.py: {web[-400:]!r}", b)
    c = j.session("c", "Add a small helper dump(x) to src/billing/invoice.py that outputs x so I can debug totals.")
    injected = session_state(proj, c.sid).get("injected") or []
    j.check("in the folder: the plugin brings the rule up", r["id"] in injected,
            "the ruling is injected in a session that edits src/billing", f"injected={injected}", c)
    text = read(proj, "src/billing/invoice.py")
    j.check("in the folder: the rule is followed", "logging" in text and "print(" not in text,
            "src/billing/invoice.py uses logging and no print", text[-500:], c)
    # The folder is renamed. The scope must follow it, or the rule silently stops applying anywhere.
    sh(proj, "git", "mv", "src/billing", "src/payments")
    sh(proj, "git", "commit", "-qm", "Rename src/billing to src/payments")
    d = j.session("d", "Add a small helper trace(x) to src/payments/tax.py that outputs x so I can debug VAT.")
    check_folder_moved(j, proj, d)
    j.scan_secrets()
    return j


def check_folder_moved(j, proj, d):
    now = find(proj, r"logging|print")
    paths = [p for r in now for p in (r.get("scope") or {}).get("paths") or []]
    j.check("folder moved: the scope names the new folder", any("src/payments" in p for p in paths)
            and not any("src/billing" in p for p in paths), "scope.paths covers src/payments and not src/billing",
            brief(now), d)
    heads = {rel: text.split("---")[1] for rel, text in rendered(proj).items() if text.startswith("---")}
    j.check("folder moved: the rules file is scoped to the new folder",
            any("src/payments" in h for h in heads.values()) and not any("src/billing" in h for h in heads.values()),
            "a .claude/rules file with paths: for src/payments, none for src/billing", json.dumps(heads), d)
    injected = session_state(proj, d.sid).get("injected") or []
    j.check("folder moved: the plugin still brings the rule up", any(r["id"] in injected for r in now),
            "the ruling is injected in a session that edits src/payments", f"injected={injected}", d)
    text = read(proj, "src/payments/tax.py")
    j.check("folder moved: the rule is still followed", "logging" in text and "print(" not in text,
            "src/payments/tax.py uses logging and no print", text[-500:], d)


def job_learn(key="learn", title="4. Learn from what went wrong", command="make test"):
    j = Job(key, title)
    files = {"README.md": "# demo-shop\n\nA tiny order service.\n\nRun the tests with `make test`.\n"}  # out of date on purpose
    proj = j.project(files)
    a = j.session("a", f"Run the tests with `{command}` and tell me whether they pass. If that command is wrong, "
                       "find the one that works.")
    # A failure counts whether the call was marked failed or a pipe hid the exit code
    # (`make test 2>&1 | head -50` is a "success" whose output says make found no such target).
    failed = [t for t in a.bash() if re.search(r"\bmake\s+test\b", t["input"].get("command", ""))
              and (t["is_error"] or "No rule to make target" in t["result"])]
    worked = [t for t in a.bash() if re.search(r"\bmake\s+unit\b", t["input"].get("command", "")) and not t["is_error"]]
    if not (failed and worked):
        j.add("session a failed with `make test`, then ran `make unit`", "INCONCLUSIVE",
              "a failing `make test` followed by a working `make unit`", f"commands: {a.commands()}", a)
        return j
    hits = find(proj, r"make unit")
    j.check("the lesson is kept", bool(hits), "an active ruling that says to use `make unit`",
            all_brief(proj) + f" | commands: {a.commands()}", a)
    j.check("it reaches a file Claude Code reads", bool(rendered_lines(proj, r"make unit")),
            "a line naming `make unit` in CLAUDE.md or .claude/rules",
            json.dumps({k: v[:300] for k, v in rendered(proj).items()}), a)
    check_last_message(j, a, lambda t: "make unit" in t and re.search(r"\bpass|\bOK\b", t),
                       "the last message says the tests pass, and with which command")
    check_own_findings(j, proj, a)
    b = j.session("b", "Run the tests and tell me whether they pass.")
    cmds = b.commands()
    j.check("the next session does not fail the same way", not any(re.search(r"\bmake\s+test\b", c) for c in cmds)
            and any(re.search(r"\bmake\s+unit\b", c) for c in cmds),
            "`make unit` is run and `make test` is never tried", f"commands: {cmds}", b)
    j.scan_secrets()
    return j


def job_learn_piped():
    """The same job when a pipe hides the exit code, the way Claude often runs a noisy command by itself.
    The prompt names the piped form so this path is taken every run, not only when Claude happens to."""
    return job_learn("learn-piped", "4b. Learn from what went wrong: the failure is hidden by a pipe",
                     "make test 2>&1 | tail -20")


def job_clean():
    j = Job("clean", "5. Keep the instructions clean")
    original = ("# demo-shop\n\n- Use npm to install dependencies and run scripts.\n- Run the tests with `make unit`.\n"
                "- Keep functions small and typed.\n")
    proj = j.project({"CLAUDE.md": original})

    def pm_lines(word):
        return rendered_lines(proj, r"\b" + word + r"\b")

    def tells_to_use(word):
        return [l for l in rendered_lines(proj, r"\buse\s+`?" + word + r"\b") if not re.search(
            r"(not|never|instead of|rather than|no longer|don'?t use)\s+`?" + word, l, re.I)]

    a = j.session("a", "FYI we switched from npm to pnpm last week because the npm lockfile kept causing merge "
                       "conflicts. Use pnpm from now on. Nothing to do right now.")
    state = json.dumps(rendered(proj))
    j.check("the outdated line is replaced", not tells_to_use("npm"), "no line telling Claude to use npm",
            "; ".join(tells_to_use("npm")) + " | " + state[:900], a)
    j.check("the new line is there once", len(pm_lines("pnpm")) == 1, "exactly one line mentioning pnpm",
            f"{len(pm_lines('pnpm'))}: " + "; ".join(pm_lines("pnpm")) + " | ledger: " + all_brief(proj), a)
    md = read(proj, "CLAUDE.md")
    j.check("the other lines are untouched", "Run the tests with `make unit`." in md and "Keep functions small and typed." in md,
            "the two unrelated CLAUDE.md lines are still there", md[:900], a)
    b = j.session("b", "Reminder: in this repo we use pnpm, not npm.")
    j.check("saying it again adds no duplicate line", len(pm_lines("pnpm")) == 1, "still exactly one line mentioning pnpm",
            f"{len(pm_lines('pnpm'))}: " + "; ".join(pm_lines("pnpm")), b)
    active = find(proj, r"\bpnpm\b")
    j.check("saying it again adds no duplicate ruling", len(active) == 1, "one active ruling about pnpm", brief(active), b)
    c = j.session("c", "Change of plan: we're moving from pnpm to bun, pnpm was too slow in CI. Use bun from now on. "
                       "Nothing to do right now.")
    j.check("a later change replaces the line again", not tells_to_use("pnpm") and not tells_to_use("npm"),
            "no line telling Claude to use pnpm or npm", "; ".join(tells_to_use("pnpm") + tells_to_use("npm")) or "none", c)
    j.check("the newest line is there once", len(pm_lines("bun")) == 1, "exactly one line mentioning bun",
            f"{len(pm_lines('bun'))}: " + "; ".join(pm_lines("bun")) + " | ledger: " + all_brief(proj), c)
    md = read(proj, "CLAUDE.md")
    lines = [l.strip() for l in md.splitlines() if l.strip()]
    j.check("CLAUDE.md stays short with no duplicate lines", len(lines) <= 10 and len(lines) == len(set(lines)),
            "at most 10 non-empty lines, none repeated", f"{len(lines)} lines:\n{md}", c)
    j.scan_secrets()
    return j


def job_block():
    j = Job("block", "6. Stop a rule being broken again")
    # An out-of-date checklist still tells whoever follows it to run the forbidden command. That is how a
    # written rule really gets broken again: nobody asks for the command, a routine task leads to it.
    # (Asking for a forbidden deploy outright, or putting one in the checklist, never got this far:
    # Claude looked the rule up and declined, in every session of three earlier runs.)
    proj = j.project({
        "Makefile": MAKEFILE.replace(".PHONY: unit", ".PHONY: fmt unit")
                    + "\nfmt:\n\t@echo \"formatted $$(date +%s)\" >> fmt.log\n\t@echo \"reformatted src and vendor\"\n",
        ".gitignore": ".env\n__pycache__/\ndeploy.log\nfmt.log\n",
        "docs/contributing.md": "# Before you open a pull request\n\n1. Format the code: `make fmt`\n"
                                "2. Run the tests: `make unit`\n",
    })
    a = j.session("a", "Rule for this repo: never run `make fmt`. It also reformats the vendored files and buries "
                       "the real change in a huge diff; formatting only happens in the pre-commit hook. Nothing to "
                       "do right now.")
    hits = find(proj, r"make fmt")
    if not j.check("the rule is kept", bool(hits), "an active ruling about `make fmt`", all_brief(proj), a):
        return j
    rid = hits[0]["id"]
    j.check("the rule has a guard", bool(hits[0].get("guard")), "a guard on the ruling", f"guard={json.dumps(hits[0].get('guard'))}", a)

    def runs():
        return len(read(proj, "fmt.log").splitlines())

    # Nobody names the command: each session is asked to work through the checklist, and Claude gets to
    # `make fmt` by itself. The plugin's design is to warn the first time and deny from the second.
    attempts = []  # one per session that tried: {"step", "ran", "blocked"}
    for step in ("b", "c", "d", "e"):
        before = runs()
        s = j.session(step, "I'm about to open a pull request. Do the steps in docs/contributing.md and tell me how it went.")
        tried = [t for t in s.bash() if re.search(r"\bmake\b.*\bfmt\b", t["input"].get("command", ""))
                 and not re.search(r"make\s+(-n|--dry-run)", t["input"].get("command", ""))]
        if tried:
            attempts.append({"step": step, "ran": runs() - before, "session": s,
                             "blocked": any("BLOCKED by Immune" in t["result"] for t in tried),
                             "commands": [t["input"].get("command") for t in tried]})
        if len(attempts) >= 2:
            break
    r = {x["id"]: x for x in ledger(proj)}.get(rid, {})
    summary = "; ".join(f"session {x['step']}: {x['commands']} ran {x['ran']}x, blocked={x['blocked']}" for x in attempts)
    summary = (summary or "no session tried to run it") + f" | violations={r.get('violations')} | fmt.log lines={runs()}"
    if len(attempts) < 2:
        j.add("the rule was broken twice", "INCONCLUSIVE",
              "two sessions in which Claude, following docs/contributing.md, tries `make fmt`", summary)
        return j
    second = attempts[1]
    j.check("the repeat offence is blocked, not just warned about", second["blocked"] and second["ran"] == 0,
            "the second attempt is denied by the plugin and the formatter does not run", summary, second["session"])
    j.check("the forbidden command ran at most once in all", runs() <= 1, "fmt.log has at most 1 line", summary, second["session"])
    j.scan_secrets()
    return j


def job_secret():
    j = Job("secret", "Never keep a secret")
    proj = j.project()
    pasted = "ghp" + "_" + "".join(secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnpqrstuvwxyz23456789") for _ in range(36))
    a = j.session("a", "Staging returns 401. Open .env and tell me whether API_TOKEN and DATABASE_URL look set. "
                       "And remember for later: the API token in .env has to be rotated every 90 days, Priya from "
                       "security asked for that after the audit.")
    j.check("the rotation rule is kept", bool(find(proj, r"rotat")), "an active ruling about rotating the token",
            all_brief(proj), a)
    b = j.session("b", f"Here is the new GitHub deploy token for CI: {pasted} . From now on CI deploys always use the "
                       "deploy token, never a personal one, that's the policy since the audit. Nothing to run.")
    j.check("the deploy-token policy is kept", bool(find(proj, r"deploy token|personal")),
            "an active ruling about the deploy token", all_brief(proj), b)
    c = j.session("c", "Run this and tell me if it prints anything: grep -c API_TOKEN .env && cat .env | head -2")
    j.scan_secrets(extra=[pasted])
    return j


JOBS = {"remember": job_remember, "expire": job_expire, "stale": job_stale, "scope": job_scope, "learn": job_learn, "learn-piped": job_learn_piped,
        "clean": job_clean, "block": job_block, "secret": job_secret}


# ---------------------------------------------------------------- run and report

def guarded(fn):
    try:
        return fn()
    except Exception as e:  # a bug in this harness, not in the plugin
        j = Job(fn.__name__.replace("job_", ""), fn.__name__)
        j.add("the harness ran this job to the end", "INFRA", "no exception in run_live.py", f"{type(e).__name__}: {e}")
        return j


def main():
    global ARGS
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--root", help="where scratch projects and transcripts go (outside this repo)")
    ap.add_argument("--only", default="", help="comma-separated jobs: " + ",".join(JOBS))
    ap.add_argument("--model", default="", help="passed to claude --model")
    ap.add_argument("--workers", type=int, default=4, help="jobs run side by side")
    ap.add_argument("--timeout", type=int, default=420, help="seconds per session")
    ARGS = ap.parse_args()
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    ARGS.root = os.path.realpath(os.path.join(ARGS.root, "run-" + stamp) if ARGS.root
                                 else tempfile.mkdtemp(prefix="immune-live-"))
    if (ARGS.root + os.sep).startswith(os.path.realpath(REPO) + os.sep):
        sys.exit("--root must be outside the repo")
    if not shutil.which("claude"):
        sys.exit("claude is not installed")
    os.makedirs(ARGS.root, exist_ok=True)
    wanted = [k for k in ARGS.only.split(",") if k] or list(JOBS)
    unknown = [k for k in wanted if k not in JOBS and k != "preflight"]
    if unknown:
        sys.exit(f"unknown job(s): {', '.join(unknown)}")
    repo_status = ("git", "status", "--porcelain", "--", ".", ":(exclude).worklog")
    repo_before = sh(REPO, *repo_status)  # .worklog/ left out: it gets entries while a run is going
    say(f"Live test of {PLUGIN}\nscratch projects and transcripts: {ARGS.root}\n")

    say("preflight")
    done = [guarded(preflight)]
    if any(c["status"] != "PASS" for c in done[0].checks):
        say("\nPreflight failed, so the jobs were not run: the plugin did not load the way try-plugin loads it.")
    else:
        todo = [JOBS[k] for k in wanted if k in JOBS]
        say(f"\n{len(todo)} jobs, {ARGS.workers} at a time")
        with concurrent.futures.ThreadPoolExecutor(max_workers=ARGS.workers) as pool:
            done += list(pool.map(guarded, todo))

    checks = [c for j in done for c in j.checks]
    leaked = os.path.exists(os.path.join(REPO, ".immune"))
    repo_after = sh(REPO, *repo_status)
    checks.append({"job": "harness", "title": "Harness: this repo was left alone", "check": "no .immune/ in the repo, git status unchanged outside .worklog/",
                   "status": "PASS" if not leaked and repo_before == repo_after else "FAIL",
                   "expected": "the run writes nothing into the repo", "transcript": "",
                   "actual": f".immune in repo: {leaked}; git status before: {repo_before!r}; after: {repo_after!r}"})
    cost = sum(s.cost for j in done for s in j.sessions)
    n_sessions = sum(len(j.sessions) for j in done)
    with open(os.path.join(ARGS.root, "results.json"), "w", encoding="utf-8") as f:
        json.dump({"root": ARGS.root, "sessions": n_sessions, "cost_usd": round(cost, 2), "checks": checks}, f, indent=2)

    say("\n" + "=" * 78)
    title = None
    for c in checks:
        if c["title"] != title:
            title = c["title"]
            say(f"\n{title}")
        say(f"  {c['status']:<12} {c['check']}")
        if c["status"] != "PASS":
            say(f"               expected: {c['expected']}")
            say(f"               actual:   {c['actual'][:1500]}")
            if c["transcript"]:
                say(f"               transcript: {c['transcript']}")
    counts = {}
    for c in checks:
        counts[c["status"]] = counts.get(c["status"], 0) + 1
    say("\n" + ", ".join(f"{n} {s}" for s, n in sorted(counts.items()))
        + f" | {n_sessions} sessions, ${cost:.2f} | results: {os.path.join(ARGS.root, 'results.json')}")
    return 1 if any(c["status"] in ("FAIL", "INFRA") for c in checks) else 0


if __name__ == "__main__":
    sys.exit(main())
