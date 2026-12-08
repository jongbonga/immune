**Their words:**

I ran a demo with real claude -p sessions, using only this plugin (like ./try-plugin), on a fresh git clone of one of my projects. In the first session, immune add failed with "command not found: immune", so nothing was kept. In a later session it worked. Find out why if you can. Either way, make the SessionStart instruction give Claude the absolute path to bin/immune, and make the PreToolUse auto-allow accept that path as well as a bare immune. Add unit tests, rerun the live preflight and remember jobs, then commit and push.

**What I did:**
- I looked for the cause and did not find it. I read the transcripts of their demo sessions: in the first one `immune add` failed with exit 127 eight seconds in, and `which immune` still failed 27 seconds later, so `immune` was missing from PATH for that whole session, not only at its start. The sessions after it, started the same way by the same script, found it. I then ran two fresh sessions in a brand-new git project with the same flags: both found `immune`. So I could not reproduce it and I do not know why that one session started without the plugin's bin/ on PATH.
- In `solution/lib/immune/hooks.py` the SessionStart instruction now gives the full path of this plugin's `bin/immune` in the command to run, and tells Claude to always use it.
- In `solution/lib/immune/sense.py` I added the launcher's path and one test for "is this Immune's own launcher": a bare `immune`, or exactly this plugin's `bin/immune`. The PreToolUse auto-allow, the filing review in PostToolUse and the guard's skip for Immune's own calls (`guard.py`) all use it. Another program called `immune`, such as a script in the project, is not auto-allowed.
- I added 3 unit tests to `tests/test_jobs.py` (T17, T17b, T17c). `tests/run`: 62 tests, all pass.
- In `tests/live/run_live.py` the "did this session file" match now accepts the full path. I added two sentences on this to README.md.
- I ran the live preflight and remember jobs: 13 PASS, 0 FAIL, 3 sessions, $0.34. In the remember session Claude filed with the full path.
- `./check`: all PASS.
- I committed all of this with this entry and pushed to origin main.

**Files changed:** solution/lib/immune/hooks.py, solution/lib/immune/sense.py, solution/lib/immune/guard.py, tests/test_jobs.py, tests/live/run_live.py, README.md, .worklog/2026-12-08T195733Z-launcher-full-path.md (new)

**Where it stands:** done, committed and pushed. Open: the cause of the one session without `immune` on PATH is not known.
