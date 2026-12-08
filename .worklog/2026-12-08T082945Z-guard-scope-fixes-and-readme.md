**Their words:**

fix the two open plugin issues, then write the README

**What I did:**
- I read the plugin and the saved live run, then asked a reviewer model for a plan. It told me to fix the guard in `anchors()` and not only in the guard code, to carry scope over only from a stale ruling and only when the new filing gives none, and to check whether a stale line adopted from CLAUDE.md is ever replaced in place.
- "Never edit `path`" guard: in `solution/lib/immune/sense.py` a file the rule says not to touch, edit, modify or change is now an anchor and gets a file guard on the edit tools, not a Bash command guard. "Use `pnpm test`, not `npm test`" still guards the command.
- Scope lost on a stale replacement: in `solution/lib/immune/__main__.py`, `immune add --overrules <stale id>` now keeps the stale ruling's scope and expiry when the filing gives none, and says so in its "kept" line. `--paths ''` gives the whole project. Overruling an active ruling with no scope still widens it.
- In `solution/lib/immune/dream.py` a stale ruling is now marked overruled by the ruling that names it. Before, it stayed stale, so a stale line adopted from CLAUDE.md was never replaced in place. My new test T14c covers this.
- In `solution/lib/immune/hooks.py` the scope-width backstop leaves alone a path scope carried over from a stale ruling. In `solution/lib/immune/expiry.py` the stale note tells Claude that scope and expiry carry over.
- I added 7 unit tests to `tests/test_jobs.py` (T5g, T5h, T5i, T5j, T14c, T11c, T11d). `tests/run`: 59 tests, all pass. One of my new tests first failed on a wrong assumption of mine about anchors; I fixed the test, not the code.
- I replayed the 67 saved rulings from the live runs through the new guard code: no guard changed.
- I added a live check, "the replacement keeps the old rule's scope", to the stale job in `tests/live/run_live.py`. It fails on the last saved run, as it should. I did not rerun the live test.
- I replaced README.md with the plugin's own README. It covers what Immune does for each job, how to install it, what it writes and where, that it makes no network calls, the commands, the hooks, the tests and the limits. I checked the install commands with `claude plugin --help` and ran `claude plugin validate .`, which passes with one warning (no marketplace description).
- `./check`: all PASS.
- I committed and pushed nothing; I was not asked to.

**Files changed:** solution/lib/immune/sense.py, solution/lib/immune/__main__.py, solution/lib/immune/dream.py, solution/lib/immune/hooks.py, solution/lib/immune/expiry.py, tests/test_jobs.py, tests/live/run_live.py, README.md, .worklog/2026-12-08T082945Z-guard-scope-fixes-and-readme.md (new)

**Where it stands:** done, not committed. The live test has not been run on these changes. The README's install commands work only once these commits are pushed to origin.
