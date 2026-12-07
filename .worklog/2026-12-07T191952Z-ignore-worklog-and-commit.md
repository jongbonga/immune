**Their words:**

Make the "repo left alone" check ignore .worklog/, then commit everything

**What I did:**
- In `tests/live/run_live.py` the "repo left alone" check now leaves `.worklog/` out of the `git status` it compares, before and after. It still fails on an `.immune/` in the repo or any other change.
- I ran the new `git status` command by hand: the work-log entries no longer show, the other changes still do. I did not rerun the live test.
- `tests/run`: 43 tests, all pass. `./check`: 1 FAIL (README.md is still the challenge brief), 1 WARN (work-log entries not committed yet, which the commits settle). It found no secrets and nothing private in the work log.
- I made three commits on `main`: the piped-failure fix with its tests (be6d3a3), the live test (a486642) and the work log so far (ab0011f). I commit this entry on its own right after writing it. I pushed nothing.

**Files changed:** tests/live/run_live.py, .worklog/2026-12-07T191952Z-ignore-worklog-and-commit.md (new)

**Where it stands:** done. Open: README.md still has to be replaced before hand-in; I was not asked to do that.
