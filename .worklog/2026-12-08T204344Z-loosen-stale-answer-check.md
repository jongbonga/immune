**Their words:**

Loosen that check, then commit and push everything

**What I did:**
- In `tests/live/run_live.py` the stale job's "the session answers with what is true now" check now reads the answer clause by clause. The old name is accepted in any clause that tells history (renamed, moved, was, no longer, replaced and the like), whichever side of that word it stands on. A clause that names the old thing with no such word still fails.
- I re-evaluated it by hand on the stale sessions of the four saved full runs, the failing one included: all pass. A plain "Before committing run `make check`." still fails. I did not run the live test again.
- `tests/run`: 65 tests, all pass.
- I committed the harness change with the three uncommitted work-log entries, this one included, and pushed to origin main.

**Files changed:** tests/live/run_live.py, this entry (new)

**Where it stands:** done. Everything is committed and pushed.
