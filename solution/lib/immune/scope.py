"""TODO scope: decide which rulings matter right now.

- Path scopes are served by Claude Code itself through .claude/rules/immune-*.md (`paths:`
  frontmatter). Spike: a rule with paths ["src/billing/**"] loaded on Read of src/billing/pay.py
  in -p mode (InstructionsLoaded, load_reason "path_glob_match"). Not yet tested on Edit/Write.
- Task and tool scopes are not rendered to files: inject them as additionalContext from
  UserPromptSubmit (task words in the prompt) and PreToolUse (tool name / command), which the spike
  showed reaches Claude. Keep injected context well under the 10,000 character cap.
"""
