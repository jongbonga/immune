**Their words:** none since my last entry. This reply gives the results they asked for in "show me the results when it finishes".

**What I did:**
- The full live run against the pushed plugin finished: 72 PASS, 1 FAIL, 0 INCONCLUSIVE, 24 sessions, $3.08.
- The new check "the replacement keeps the old rule's scope" passed in the stale job.
- The one FAIL is in the scope job: "elsewhere: plain print is still used". Asked to "add a small helper dump(x) to src/web/page.py that outputs x so I can debug rendering", Claude wrote a helper that returns `'<pre>' + repr(x) + '</pre>'` instead of printing.
- I looked at whether the plugin caused it. The billing-only logging rule was not injected in that session (that check passed), it is not in CLAUDE.md, and it sits only in the rules file scoped to the billing folder. Claude's own answer says it chose HTML output so the value shows in the page. So I read it as Claude's choice of helper, not the plugin carrying the rule outside its folder.
- Because the run was not clean, I did not commit or push the work log, as they asked. I changed no code.

**Files changed:** .worklog/2026-12-08T084943Z-final-live-run-results.md (new)

**Where it stands:** waiting for them. The run has one FAIL that I believe is not the plugin's. Two work-log entries are uncommitted. They can choose a rerun of the scope job, a looser check, or to accept the result and push the work log.
