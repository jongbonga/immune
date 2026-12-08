**Their words:**

Loosen that check so it fails only if the logging rule leaked into src/web. 
Re-evaluate it on the saved run, then commit and push everything including the work log.

**What I did:**
- In `tests/live/run_live.py` I replaced the scope job's "elsewhere: plain print is still used" check with "elsewhere: the billing rule does not leak into src/web". It fails only if `src/web/page.py` uses `logging` or a logger, or if Claude's answer in that session mentions logging or the audit trail. Whether Claude prints, returns HTML or does something else is no longer judged.
- I re-evaluated the new check by hand on the saved final run (run-20261208T084714Z). It passes: `page.py` holds only `render` and a `dump` that returns `<pre>…</pre>`, and none of Claude's text in that session mentions logging or the audit trail. With that, the saved run comes to 73 PASS, 0 FAIL. I did not run the live test again.
- I committed the harness change and all uncommitted work-log entries, including this one, and pushed to origin main.

**Files changed:** tests/live/run_live.py, .worklog/2026-12-08T084743Z-final-live-run-started.md (new), .worklog/2026-12-08T084943Z-final-live-run-results.md (new), .worklog/2026-12-08T085527Z-scope-leak-check-and-push.md (new)

**Where it stands:** done. Everything is committed and pushed.
