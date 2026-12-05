"""TODO sense: turn hook events into candidate rulings.

- Failures arrive only as PostToolUseFailure (spike, Claude Code 2.1.x). There are no separate
  stdout/stderr/exit-code fields: `error` is one string, "Exit code N\n<stdout and stderr merged>".
  Parse N from the first line; the rest is the output. Pair a failure with the next successful
  PostToolUse for a similar command to learn "X fails here, Y works" (a lesson).
- PostToolUse for Bash carries tool_response.stdout / .stderr, no exit code (success implied).
- UserPromptSubmit carries `prompt`: the primary recorder is the session's own Claude, told by a
  standing instruction to call `immune add`; keyword spotting here is only a safety net.
- Stop carries `last_assistant_message`.
"""
