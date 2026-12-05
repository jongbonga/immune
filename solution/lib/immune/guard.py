"""TODO guard: stop a written rule being broken again.

A ruling's `guard` holds a pattern on tool name + input. In PreToolUse: on a match, warn with
additionalContext before the first breach; deny (permissionDecision "deny" + reason, which the spike
showed blocks the Bash call) from the second. A denied call produces no PostToolUse or
PostToolUseFailure event, so violations must be counted here, in PreToolUse. Never exit 2 by accident.
"""
