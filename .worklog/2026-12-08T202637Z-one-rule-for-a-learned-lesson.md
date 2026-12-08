**Their words:**

I'm seeing two rules for pnpm validate:data: the lesson Immune learned and one Claude filed right after, with "why: not stated". They should be one. Fix it and commit.

**What I did:**
- I read the two rulings in their demo project's ledger. Immune learned "Use `pnpm validate:data`, not `pnpm validate`." from the failure and its fix; eight seconds later Claude filed the same thing in its own words, scoped to the task "validate", with why "not stated". Nothing told Claude the lesson was already kept, and the two did not count as duplicates because their scopes differ.
- In `solution/lib/immune/hooks.py` the PostToolUse hook now tells Claude when it has learned a lesson: its id, text and reason, and not to file it again.
- In `solution/lib/immune/dream.py`, as a backstop, a ruling credited to Claude that names both commands of a lesson Immune already learned is folded into that lesson. The lesson stays, with its reason and guard. A rule a person said about the same commands is kept as its own rule.
- I added 3 unit tests to `tests/test_jobs.py` (T7i, T7j, T7k). `tests/run`: 65 tests, all pass. One assertion of mine was wrong at first (a count); I fixed the test.
- I ran the new code on a copy of their demo project's `.immune/`: the lesson stays active and Claude's copy is retired. I did not touch their demo project itself and did not run the live test.
- `./check`: all PASS.
- I committed this with the uncommitted work-log entries. I did not push; they asked for a commit.

**Files changed:** solution/lib/immune/hooks.py, solution/lib/immune/dream.py, tests/test_jobs.py, this entry (new)

**Where it stands:** done, committed, not pushed. Their demo project's ledger still holds both rules until Immune next tidies there with this version (any session start, or `immune dream`).
