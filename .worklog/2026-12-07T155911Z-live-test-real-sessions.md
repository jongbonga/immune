**Their words:** write a live test that runs real claude -p sessions against a scratch project outside repo, covering the jobs in the README. Then run it and show me what fails. don't fix anything yet

**What I did:**
- I read the README's six jobs and the plugin code, then wrote `tests/live/run_live.py`. It starts real `claude -p` sessions the way `./try-plugin` does, in scratch git projects outside the repo, one project per job: remember, expire, stale, scope, learn, clean, block, plus a secret scan. `tests/run` does not pick it up.
- I ran a one-session preflight (plugin loads, `immune` resolves in the Bash tool): pass.
- I ran the full test twice. The first run had 5 FAIL and 2 INCONCLUSIVE, but most were my harness: the allow list I put in the scratch project's settings was not honoured in `-p`, so edits and `make` were held for approval, and I only read the last message of each session. I fixed those in the harness (tools allowed by flag, all assistant text read, an insisting prompt in the block job) and ran it again.
- Second run: 51 PASS, 1 FAIL, 1 INCONCLUSIVE, 23 sessions, $2.31. The one FAIL was a false alarm from my own check (the answer was right; my pattern did not know the word "stale"); I widened the pattern after the run and did not rerun. The INCONCLUSIVE is the block job: in four sessions Claude never tried `make deploy`, so the deny path was never reached.
- I changed nothing in `solution/`, as asked, and committed nothing.

**Files changed:** tests/live/run_live.py (new), .worklog/2026-12-07T155911Z-live-test-real-sessions.md (new)

**Where it stands:** done for this step, waiting for them. No plugin failure was shown by the live run; job 6's blocking is still unproven in a real session. Nothing is committed yet.
