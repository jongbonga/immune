"""TODO expiry: end rulings whose condition is met, and flag ones the code has moved away from.

expires.type: never | date (arg ISO date) | branch-merged (arg branch) | file-gone (arg path) |
session (arg session id). anchors[] name files/symbols a ruling talks about; if an anchor no longer
exists in the tree, mark the ruling stale and say so at the next SessionStart.
"""
