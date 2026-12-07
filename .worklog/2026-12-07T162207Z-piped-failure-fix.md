**Their words:** now fix the piped failure miss in job 4

**What I did:**
- I fixed the plugin so a failure hidden by a pipe is still learned. In `solution/lib/immune/sense.py` I added `bare()` (takes off `2>&1`, a trailing `| head`, a trailing `; echo "exit: $?"` or `|| true`) and `masked_failure()` (reads the output of such a "successful" call). In `solution/lib/immune/hooks.py` the PostToolUse handler now records that as a failure, and commands are compared and written into lessons without their plumbing.
- A reviewer model I consulted pointed out that my first version could record a command that worked as a failure (for example `npm install | tail` printing a warning). I narrowed it: with no exit code, only output saying the command never started counts (command not found, no rule to make target, missing script and the like), warning lines are skipped, an echoed `$?` of 0 is believed, `&&` is no longer treated as hiding the status, and nothing is cut inside quotes.
- I added 5 unit tests to `tests/test_jobs.py` (T7d to T7h). `tests/run`: 43 tests, all pass.
- In `tests/live/run_live.py` I made job 4 count a piped failure as a failure instead of inconclusive, and added a second live job, `learn-piped`, whose prompt names `make test 2>&1 | tail -20`.
- I ran both learn jobs live (5 sessions, $0.55): 12 of 12 checks pass. In the piped one, the session ran `make test 2>&1 | tail -20`, then `make unit 2>&1 | tail -20`, the plugin kept "Use `make unit`, not `make test`.", and the next session ran `make unit` only. Before that I had also run the plain learn job once (pass, but Claude did not pipe) and replayed the commands of the earlier failed session through the real hook entry point in a scratch folder (lesson kept).
- I did not rerun the other live jobs after this change.

**Files changed:** solution/lib/immune/sense.py, solution/lib/immune/hooks.py, tests/test_jobs.py, tests/live/run_live.py, .worklog/2026-12-07T162207Z-piped-failure-fix.md (new)

**Where it stands:** done, waiting for them. The other live jobs have not been rerun against the changed plugin. Nothing is committed.
