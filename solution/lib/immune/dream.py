"""TODO dream: tidy the ledger between sessions (merge duplicates, expire, mark stale, re-render).

Spike (claude -p, 2.1.x): SessionEnd fires but is cancelled about a second in, even with
"timeout": 60; a plain `&` child died with it. Only a double-fork + setsid child survived.
So: SessionEnd does at most ~1s of work or detaches that way; the reliable path is Stop plus a
catch-up at the next SessionStart (run dream if the last run is older than the ledger).
"""
