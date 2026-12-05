"""Engine tests: recorded hook inputs + sample rulings, no Claude calls.

Run: tests/run   (or python3 -B tests/test_immune.py)
Canary secrets are built at runtime from pieces, so no key-shaped literal sits in the repo.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "solution", "lib"))
from immune import ledger, render  # noqa: E402
from immune.scrub import env_values, scrub  # noqa: E402

LAUNCHER = os.path.join(ROOT, "solution", "bin", "immune")
FIXTURES = os.path.join(ROOT, "tests", "fixtures", "hooks.jsonl")

CANARIES = {
    "aws": "AK" + "IA" + "FAKECANARY000001",
    "github": "gh" + "p_" + "FakeCanary" * 4,
    "github-pat": "github" + "_pat_" + "FakeCanary_" * 4,
    "stripe": "sk" + "_live_" + "FakeCanary0001",
    "anthropic": "sk" + "-ant-" + "FakeCanary-" * 3,
    "openai": "sk" + "-" + "FakeCanaryFakeCanary99",
    "npm": "np" + "m_" + "FakeCanary" * 4,
    "slack": "xo" + "xb-" + "0000-FakeCanary",
    "jwt": "ey" + "JFakeCanary0." + "ey" + "JFakeCanary1.FakeCanarySig",
    "pem": "-----BEGIN " + "RSA PRIVATE" + " KEY-----\nFAKECANARYBODY\n-----END RSA PRIVATE KEY-----",
    "url": "postgres://admin:" + "FakeCanaryPw9" + "@db.example.test/app",
    "bearer": "Bea" + "rer " + "FakeCanaryBearerToken000",
    "assign": "API_" + "KEY=" + "fakecanaryassign",
    "entropy": "Q7vX2mK9pL4nR8sT1wY6zB3c",
}
ENV_CANARY = "envCanaryValue-not-a-key"
# The part of each canary that must never be written (prefixes like "API_KEY=" may stay).
SECRET_BITS = [v for k, v in CANARIES.items() if k not in ("pem", "url", "bearer", "assign")] + [
    "FAKECANARYBODY", "FakeCanaryPw9", "FakeCanaryBearerToken000", "fakecanaryassign"]


def project():
    d = tempfile.mkdtemp(prefix="immune-test-")
    with open(os.path.join(d, ".env"), "w") as f:
        f.write(f"DB_PASSWORD={ENV_CANARY}\nDEBUG=true\nPORT=3000\n")
    return d


def ruling(**kw):
    base = dict(text="Use pnpm, not npm.", why="the lockfile is pnpm-lock.yaml", who="Jo",
                source={"session": "s-123456789", "quote": "we use pnpm here"},
                scope={"paths": [], "tasks": [], "tools": []}, when="2026-12-05T10:00:00Z")
    base.update(kw)
    return ledger.new(base.pop("text"), base.pop("why"), base.pop("who"), base.pop("source"), base.pop("scope"), **base)


def read(p):
    return ledger.read(p)


class Schema(unittest.TestCase):
    def test_complete_ruling_is_accepted(self):
        self.assertEqual(ledger.validate(ruling()), [])

    def test_missing_fields_are_rejected(self):
        p = project()
        for bad in (dict(why=""), dict(who=""), dict(source={"session": "x"}),
                    dict(scope={"paths": []}), dict(kind="whim"), dict(status="maybe")):
            with self.assertRaises(ValueError):
                ledger.append(p, ruling(**bad))
        self.assertEqual(ledger.load(p), {})

    def test_append_only_latest_wins(self):
        p = project()
        r = ledger.append(p, ruling())
        ledger.append(p, dict(r, hits=3))
        self.assertEqual(len(read(ledger.path(p)).splitlines()), 2)
        self.assertEqual(ledger.load(p)[r["id"]]["hits"], 3)


class Scrub(unittest.TestCase):
    def test_every_canary_is_removed(self):
        env = {ENV_CANARY: "DB_PASSWORD"}
        for name, value in CANARIES.items():
            out = scrub(f"note: {value} end", env)
            self.assertIn("<secret:", out, name)
            self.assertNotIn(value, out, name)
        self.assertEqual(scrub(f"pw is {ENV_CANARY}", env), "pw is <secret:DB_PASSWORD>")

    def test_env_values_skip_trivial(self):
        self.assertEqual(env_values(project()), {ENV_CANARY: "DB_PASSWORD"})

    def test_ordinary_text_is_unchanged(self):
        r = ruling()
        r["text"] = "Leave src/legacy/checkout_controller_v2.py alone until the redesign merges (true, port 3000)."
        r["anchors"] = ["9f2c1e7a4b3d5e6f7a8b9c0d1e2f3a4b5c6d7e8f", "123e4567-e89b-12d3-a456-426614174000"]
        p = project()
        self.assertEqual(ledger.append(p, dict(r)), r)

    def test_canaries_never_reach_any_output(self):
        p = project()
        planted = " ".join(CANARIES.values()) + " " + ENV_CANARY
        ledger.append(p, ruling(text="Global " + planted, why="because " + planted,
                                source={"session": "s-1", "quote": planted}))
        ledger.append(p, ruling(text="Scoped " + planted, why="because " + planted, when="2026-12-05T11:00:00Z",
                                source={"session": "s-1", "quote": planted},
                                scope={"paths": ["src/billing/**"], "tasks": [], "tools": []}))
        render.render(p)
        outputs = [ledger.path(p), os.path.join(p, "CLAUDE.md"),
                   os.path.join(p, ".claude", "rules", "immune-src-billing.md"),
                   os.path.join(p, ".immune", "CASEBOOK.md")]
        for out in outputs:
            text = read(out)
            for bit in SECRET_BITS + [ENV_CANARY]:
                self.assertNotIn(bit, text, f"{bit!r} leaked into {out}")


class Render(unittest.TestCase):
    def test_idempotent_and_keeps_outside_text(self):
        p = project()
        with open(os.path.join(p, "CLAUDE.md"), "w") as f:
            f.write("# My project\n\nAbove the block.\n")
        ledger.append(p, ruling())
        ledger.append(p, ruling(text="Amounts are integer cents.", why="float rounding bit us",
                                scope={"paths": ["src/billing/**"], "tasks": [], "tools": []}))
        self.assertTrue(render.render(p))
        with open(os.path.join(p, "CLAUDE.md"), "a") as f:
            f.write("\nBelow the block.\n")
        snapshot = {f: read(os.path.join(p, f)) for f in
                    ("CLAUDE.md", ".claude/rules/immune-src-billing.md", ".immune/CASEBOOK.md")}
        self.assertFalse(render.render(p))
        for f, text in snapshot.items():
            self.assertEqual(read(os.path.join(p, f)), text, f)
        md = snapshot["CLAUDE.md"]
        self.assertTrue(md.startswith("# My project\n\nAbove the block.\n"))
        self.assertTrue(md.endswith("\nBelow the block.\n"))
        self.assertIn("Use pnpm, not npm. (why: the lockfile is pnpm-lock.yaml; Jo, 2026-12-05; scope: whole project", md)
        self.assertNotIn("integer cents", md)
        rule = snapshot[".claude/rules/immune-src-billing.md"]
        self.assertTrue(rule.startswith('---\npaths: ["src/billing/**"]\n---\n'))
        self.assertIn("integer cents", rule)

    def test_no_claude_md_without_rulings(self):
        p = project()
        render.render(p)
        self.assertFalse(os.path.exists(os.path.join(p, "CLAUDE.md")))

    def test_block_capped(self):
        p = project()
        for i in range(45):
            ledger.append(p, ruling(text=f"Rule number {i}.", when=f"2026-12-05T10:{i:02d}:00Z"))
        render.render(p)
        md = read(os.path.join(p, "CLAUDE.md"))
        block = md[md.index(render.START):md.index(render.END)]
        self.assertEqual(sum(1 for l in block.splitlines() if l.startswith("- ")), 40)


class Hooks(unittest.TestCase):
    def test_recorded_events_fail_open(self):
        p = project()
        for line in ledger.read(FIXTURES).splitlines():
            rec = json.loads(line)
            rec["input"]["cwd"] = p
            res = subprocess.run([LAUNCHER, "hook", rec["event"]], input=json.dumps(rec["input"]),
                                 capture_output=True, text=True, env=dict(os.environ, CLAUDE_PROJECT_DIR=p))
            self.assertEqual(res.returncode, 0, rec["event"] + res.stderr)
        self.assertFalse(os.path.exists(os.path.join(p, ".immune", "errors.log")))

    def test_cli_add_renders(self):
        p = project()
        env = dict(os.environ, CLAUDE_PROJECT_DIR=p)
        res = subprocess.run([LAUNCHER, "add", "--text", "Run tests with make test.", "--why", "npm test skips setup"],
                             capture_output=True, text=True, env=env)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("make test", read(os.path.join(p, "CLAUDE.md")))
        res = subprocess.run([LAUNCHER, "add", "--text", "x", "--why", ""], capture_output=True, text=True, env=env)
        self.assertEqual(res.returncode, 1)


if __name__ == "__main__":
    unittest.main(verbosity=1)
