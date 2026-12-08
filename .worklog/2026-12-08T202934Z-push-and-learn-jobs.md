**Their words:**

Push, then rerun the learn and learn-piped live jobs.

**What I did:**
- I pushed b6e861e to origin main.
- I ran the live learn and learn-piped jobs (the preflight runs with them): 12 PASS, 0 FAIL, 4 INCONCLUSIVE, 5 sessions, $0.56.
- In both jobs the lesson was kept, reached CLAUDE.md, and the next session ran `make unit` first time. Each project's ledger holds one rule, the lesson, and nothing else.
- The 4 INCONCLUSIVE are the two checks per job that need Claude to file a rule itself ("the last message is still the answer after filing", "what Claude worked out itself is not credited to the user"). Claude did not run `immune add` in either session, which is what the last fix was for, and it ended its answer with a "Kept:" line about the lesson. The hook's note itself is not in the saved transcripts, so I judge that it arrived by what Claude did.
- I changed no code and committed nothing.

**Files changed:** this entry only (new)

**Where it stands:** done. This work-log entry is not committed.
