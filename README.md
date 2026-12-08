# Immune: a project memory for Claude Code

Immune is a Claude Code plugin that remembers what was agreed in a project and why, and brings it back at the moment it matters. It ends rules whose time is up, follows code that moved, learns from commands that failed, and blocks a rule that keeps being broken.

The name: a project builds up an immune system. It remembers what hurt it once and reacts faster the next time.

## Install

You need Claude Code, git, and Python 3.9 or newer on `PATH`. Immune uses only the Python standard library, so there is nothing to `pip install`.

In Claude Code:

```text
/plugin marketplace add jongbonga/immune
/plugin install immune@immune
```

Or from a terminal: `claude plugin marketplace add jongbonga/immune`, then `claude plugin install immune@immune` (add `--scope project` to install it for one project only).

Restart Claude Code in your project. Immune starts working at the next session start; there is nothing to set up.

To try it from a clone of this repo without installing it:

```bash
./try-plugin ~/some-project          # Claude in that project with only this plugin loaded
claude --plugin-dir /path/to/immune/solution   # or with your own setup as well
```

If Python is missing, the hooks do nothing and Claude Code shows one warning at session start. A hook that fails for any other reason logs the error to `.immune/errors.log` and lets the session go on. Immune never blocks a session by accident.

## What it does

When a session starts, Immune tells Claude to file every decision, convention, correction or temporary rule the moment it hears it, with one call:

```bash
immune add --text 'Store money as integer cents.' --why 'float rounding broke invoices' \
  --who 'the user' --quote 'we keep money in cents, floats broke invoices' [--paths 'src/billing/**'] \
  [--tasks deploy] [--tools 'git push'] [--expires branch-merged:redesign] [--overrules <id>]
```

Each kept rule is a **ruling**: the instruction, why, who said it, when, their exact words, where it applies, when it ends, and a guard if it can be enforced. Hooks then do the six jobs.

### 1. Remember what was agreed, and why

- Claude files the decision with who, when, why and the quoted words. Rulings that apply everywhere go into a marked block in `CLAUDE.md`, so every later session starts with them.
- **Safety net:** if a message reads like a decision ("from now on", "we agreed", "never", "leave … alone") and nothing was filed by the end of the turn, the Stop hook asks Claude once to file it. Then Claude gives its answer again, so the final message is still the answer.
- **Who said it:** Immune keeps the user's own messages for the session, scrubbed. If a rule filed as "the user" names something the user never wrote, it is credited to Claude as its own finding. A user who only asked "what do I run before committing?" did not decide `make verify`.
- Lines already in `CLAUDE.md` and `.claude/rules/*.md` are adopted as rulings too, so they can expire, go stale and be replaced like the rest.

### 2. Know when a rule stops applying

- **Expiry:** `--expires` takes `branch-merged:<branch>`, `date-passed:YYYY-MM-DD`, `tag-exists:<tag>` or `file-deleted:<path>`. The condition is checked with git and the file system at session start, at the end of each turn, and after git commands or edits to `package.json` or a Makefile. A rule whose condition is met is retired from the instruction files.
- **Moved code:** every path, `make` target and package script a rule names in backticks is an anchor. When an anchor disappears:
  - if git shows the rename (or a close match exists), the rule is replaced with the new name in its text, scope and guard;
  - if not, the rule is marked stale and taken out of Immune's own block and rules files, and Claude is asked what replaced it. A stale line in your own `CLAUDE.md` stays until its replacement is filed, then is replaced on the same line.

  A replacement keeps the old rule's scope and expiry unless new ones are given.

### 3. Apply a rule only where it belongs

| Scope | How it reaches Claude |
| --- | --- |
| Whole project | The marked block in `CLAUDE.md`. |
| Folders (`--paths`) | `.claude/rules/immune-<folder>.md` with `paths:` frontmatter, which Claude Code loads only when it works on a matching file. Also injected by the PreToolUse hook. |
| Tasks (`--tasks deploy`) | Injected when the user's message is about that task. These rules are in no file. |
| Tools (`--tools 'git push'`) | Injected just before a matching tool call. These rules are in no file. |

Each rule is injected at most once per session. The scope comes from what the user said, not from the file Claude has open: a rule about "all money amounts" filed for `src/billing/**` alone gets that folder scope dropped.

### 4. Learn from what went wrong

- A Bash command that fails because of the environment (command not found, no such script or target, missing module), followed within a few calls by a command that does the same job and works, becomes a lesson: "Use `pnpm test:unit`, not `npm test`."
- A failure hidden by plumbing still counts, for example `make test 2>&1 | head` or `cmd; echo $?`.
- Real test failures are not lessons, and the fixing command is never blocked by its own lesson.

### 5. Keep the instructions clean

- **Overrule, don't add:** a new ruling replaces the one it contradicts, by `--overrules`, by the same topic, or by a choice ("use pnpm, not npm" replaces "use npm"). It is never added next to it.
- An adopted line in `CLAUDE.md` or a rules file is replaced **in place**, on the same line. Near-duplicates are merged into the oldest one, and exact duplicate lines in those files are removed.
- The `CLAUDE.md` block is capped at 40 lines; anything past that is in `.immune/CASEBOOK.md`.
- Rendering is stable: running it twice changes nothing.

### 6. Stop a rule being broken again

Rules that forbid something get a narrow guard, checked in the PreToolUse hook:

- **Commands:** "Use pnpm, not npm" blocks `npm` only where it stands as a command. `pnpm`, `npx` and `grep npm package.json` still run.
- **Files:** "Leave `src/legacy/` alone", "Never edit `config/prod.yml`" and "Don't touch `schema.py`" guard the edit tools (Edit, Write, MultiEdit, NotebookEdit) on those paths.

The first breach is allowed with a warning. From the second, the call is denied, and the denial gives the rule's id, who, why and what to do instead. If the user wants an exception, Claude files it with `--overrules`.

### Never keep a secret

Every string Immune writes passes through one scrubber first. It removes:

- values from the project's `.env*` files (`.env.example` and the like are skipped);
- private keys;
- known key shapes (AWS, GitHub, Stripe, Anthropic, OpenAI, npm, Slack, Google, JWT);
- passwords in URLs and bearer tokens;
- `SECRET=…`-style assignments;
- high-entropy tokens.

Each becomes `<secret:NAME>`, and the original value is never stored. Your home folder is written as `~`.

## What it writes, and where

All in the project, nothing outside it.

| Path | What | Who it's for |
| --- | --- | --- |
| `.immune/ledger.jsonl` | Every ruling, append-only. Each change adds a new full snapshot, and the last one wins. | Immune |
| `.immune/CASEBOOK.md` | One paragraph per ruling, whatever its status: who, when, why, the quote, scope, hits, violations, what replaced it. | People |
| `.immune/sessions/<session>.json` | Per-session state: the user's messages in that session (scrubbed, at most 24,000 characters), what was injected, a pending decision. | Immune |
| `.immune/events.jsonl` | The last 200 Bash failures and their fixes (scrubbed). | Immune |
| `.immune/errors.log` | Hook errors (scrubbed), if any. | Debugging |
| `.immune/ledger.lock` | Lock file for concurrent hooks. | Immune |
| `CLAUDE.md` | A block between `<!-- immune:start -->` and `<!-- immune:end -->` holding project-wide rulings. Text outside it is left alone, except adopted lines, which are replaced in place, and exact duplicates, which are removed. | Claude |
| `.claude/rules/immune-*.md` | Folder-scoped rulings with `paths:` frontmatter. Created and deleted by Immune. Your own rules files are never deleted, only edited the same way as `CLAUDE.md`. | Claude |

Whether to commit `.immune/` is your choice. The ledger and casebook are meant to be shared with the team. `sessions/` and `events.jsonl` hold scrubbed prompts and command output, so you may want them in `.gitignore`.

## Commands

```text
immune add ...          keep a ruling (Claude calls this; you can too)
immune list [--all]     active rulings, or every one with its status
immune retire <id>      stop using a ruling
immune status           counts by status, and where the ledger is
immune dream            tidy now: expiry, staleness, overrules, duplicates, render
```

Claude is given the full path of the plugin's `bin/immune` at session start, so filing does not depend on `immune` being on `PATH`. Claude's own calls to it, by that path or as a bare `immune`, are allowed without a permission prompt, but only when the call runs it alone, with no chaining, pipes or substitution. Another program that happens to be called `immune` is not allowed this way.

## Network and model calls

None. Immune makes no network calls and no model calls of its own. The only outside program it runs is `git`, for read-only queries such as `git log`, `git rev-parse` and `git merge-base`. Recording relies on the session's own Claude, which is told what to file by the session-start instruction.

## How it is built

```text
solution/
  .claude-plugin/plugin.json
  hooks/hooks.json          every hook event -> bin/immune hook <Event>
  bin/immune                finds Python 3.9+, runs the package (also the CLI)
  lib/immune/
    hooks.py                one handler per event; the standing instruction
    ledger.py               append-only ledger, session state, events, locking
    sense.py                reading text and commands: decisions, anchors, choices, guards, failures
    scope.py                which rulings matter right now
    expiry.py               expiry conditions, stale anchors, renames
    dream.py                tidy: expire, overrule, merge, render
    adopt.py                adopt existing lines; replace them in place
    render.py               CLAUDE.md block, rules files, casebook
    guard.py                warn, then deny
    scrub.py                the secret scrubber
```

| Hook | What Immune does |
| --- | --- |
| SessionStart | Adopts existing lines, tidies, gives the standing instruction and any changes since last time. |
| UserPromptSubmit | Keeps the user's words (scrubbed), flags a likely decision, injects task-scoped rulings. |
| PreToolUse | Allows `immune` itself, checks guards, injects path- and tool-scoped rulings. |
| PostToolUse | Reviews a fresh filing (who, scope), turns a failure and its fix into a lesson, tidies after git commands. |
| PostToolUseFailure | Records the failure. |
| Stop | Asks once to file a decision that was missed, then tidies. |

## Tests

```bash
tests/run                                          # unit tests: the six jobs through recorded hook inputs, no Claude usage
python3 -B tests/live/run_live.py --root /tmp/x    # live: real `claude -p` sessions per job, costs Claude usage
```

The live test starts each session the way `./try-plugin` does, then checks what is on disk, which tools were called and what Claude answered. It needs a folder outside this repo.

## Limits

- Guards are narrow on purpose. A file guard covers Claude's edit tools, not `sed -i` or `echo >` in Bash. A command guard matches the command where it stands as a command, not every mention of it.
- Recording depends on Claude following the standing instruction. The Stop-hook safety net catches a missed decision only when the user's words read like one.
- A folder that is split across several places by a move is not followed. The rule keeps its old scope until someone replaces it.
