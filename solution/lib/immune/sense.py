"""Reading text and commands: the keyword safety net, anchors, choices, guards, failures.

The primary recorder is the session's own Claude, told at SessionStart to file decisions with
`immune add`. score() is only the safety net that makes the Stop hook ask once if nothing was filed.

Spike facts (Claude Code 2.1.x): a failed Bash call fires only PostToolUseFailure, whose `error` is
one string "Exit code N\\n<stdout and stderr merged>"; a successful one fires PostToolUse with
tool_response.stdout/stderr and no exit code.

Live-test fact: Claude often runs `make test 2>&1 | head -50` or `cmd; echo "exit: $?"`. The pipe or
the echo decides the exit status, so the call counts as a success even when `cmd` failed. bare() takes
that plumbing off, and masked_failure() reads the output of such a call for the failure instead.

Live-test fact: Claude files what it worked out itself as the user's decision (asked "what do I run
before committing?", it read the Makefile and filed `make verify` with who "the user"), and scopes a
rule to the folder it happens to be working in ("all money amounts are integer cents", said while
editing src/billing/tax.py, filed for src/billing/** only). unsaid() and unnamed_paths() compare a
filing with the words it came from, so hooks.review can put both right.
"""
import os
import re
import shlex

# bin/immune of this plugin. Claude is given this full path: a bare `immune` works only when Claude Code has
# put the plugin's bin/ on PATH, and one live session started without it ("command not found: immune").
LAUNCHER = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "bin", "immune")


def ours(word):
    """True if a command word is Immune's own launcher: a bare `immune`, or the full path of this plugin's
    bin/immune. Any other path that merely ends in /immune (a script in the project, say) is not."""
    if word == "immune":
        return True
    return os.path.isabs(word or "") and os.path.basename(word) == "immune" and \
        os.path.realpath(word) == os.path.realpath(LAUNCHER)

STRONG = re.compile(
    r"\b(from now on|going forward|from today|always|never|we (?:decided|agreed|use|prefer|switched|moved)|"
    r"(?:i|we)'ve (?:decided|agreed|switched|moved)|let'?s (?:use|keep|go with|stick)|instead of|no longer|"
    r"stop using|remember|convention|policy|prefer|leave .{1,60} alone|is deprecated|said (?:that|we))\b", re.I)
WEAK = re.compile(r"\b(don'?t|do not|until|make sure|must|rule)\b", re.I)
OURS = re.compile(r"\b(we|our|us|in this (?:project|repo|codebase)|the team)\b", re.I)
SMALL_TALK = re.compile(r"^\s*(hi|hello|hey|thanks|thank you|ok|okay|cool|great|nice|good (?:morning|night))\b", re.I)

VERBS = {"use", "run", "call", "touch", "edit", "modify", "change", "commit", "push", "install", "the", "a", "an"}
STOP = {"the", "a", "an", "to", "for", "of", "and", "or", "in", "on", "with", "it", "this", "that", "is", "be",
        "we", "you", "our", "here", "there", "all", "any", "please", "when", "always", "now", "only"}
NEG = re.compile(r"\b(?:not|never|instead of|no longer|don'?t|do not|stop using|avoid|rather than)\s+((?:(?:use|run|call|using|touch|edit|modify|change|the|a|an)\s+){0,2})(`[^`]+`|[\w@./:+-]+)", re.I)
POS = re.compile(r"\b(?:use|run|prefer|with|via|switch to|go with)\s+(`[^`]+`|[\w@./:+-]+)", re.I)
HANDS_OFF = re.compile(r"\b(leave .{0,80}alone|don'?t (?:touch|edit|modify|change)|do not (?:touch|edit|modify|change)|"
                       r"never (?:touch|edit|modify|change)|read[- ]only|is frozen|hands off)\b", re.I)
OFF_VERB = re.compile(r"\b(touch|edit|modify|change)\b", re.I)
PROBES = {"ls", "cat", "echo", "pwd", "which", "head", "tail", "grep", "rg", "find", "type", "command", "cd", "wc",
          "immune", "true", "false", "test", "stat", "file", "tree", "less", "more", "env", "printenv", "sed", "awk"}
ENV_FAILURE = re.compile(
    r"command not found|(?:script|module|target|executable|program) not found|: not found$|no such file|"
    r"missing script|unknown (?:command|option|script|target|flag)|no rule to make target|is not recognized|"
    r"modulenotfounderror|cannot find module|enoent|^usage:|unrecognized (?:option|argument|command)|"
    r"not installed|requires (?:node|python|ruby|java|go|version|a newer)|unsupported engine|did you mean|"
    r"permission denied|no module named", re.I | re.M)


FILTERS = {"head", "tail", "grep", "egrep", "rg", "tee", "cat", "less", "more", "sed", "awk", "cut", "sort", "uniq",
           "wc", "tr", "column", "fold", "nl", "xargs"}
REDIRECT = re.compile(r"\s*(?<![\w/.-])\d?(?:>>?|>&|&>)\s*(?:&\d|/dev/null)(?=\s|$|[;|&])")
SPEAKERS = {"sh", "bash", "zsh", "dash", "env", "error", "usage", "fatal", "npm", "pnpm", "yarn", "traceback",
            "modulenotfounderror", "importerror", "filenotfounderror", "permissionerror"}
STATUS_TAIL = re.compile(r"\s*(?:;|\|\|)\s*(?:echo|printf|true|:)(?:\s[^;|&]*)?$")  # not &&: it hides nothing
# With no exit code to go by, only output that says the command never started counts as a failure.
NEVER_RAN = re.compile(
    r"command not found|: not found$|no rule to make target|missing script|unknown (?:command|script|target)|"
    r"is not recognized|no module named|cannot find module", re.I)


def bare(cmd):
    """The command without its output plumbing: redirections to /dev/null or another stream, a trailing
    pipe into a filter (`| head -50`), a trailing `; echo "exit: $?"` or `|| true`. `cd api && npm test`
    stays whole. Returns the command unchanged when nothing safe can be taken off."""
    cmd = (cmd or "").strip()
    if not cmd or any(c in cmd for c in "`\n") or "$(" in cmd or "<<" in cmd:
        return cmd
    out = cmd
    while True:
        m = STATUS_TAIL.search(out)
        new = out[:m.start()] if m and _outside_quotes(out, m.start()) else out
        cut = new.rfind("|")
        if cut > 0 and new[cut - 1] != "|" and new[cut + 1:cut + 2] != "|" and _outside_quotes(new, cut) and \
                program(new[cut + 1:]) in FILTERS and not re.search(r"[;&|]", new[cut + 1:]):
            new = new[:cut]
        new = new.strip()
        if new == out:
            break
        out = new
    return _no_redirects(out) or cmd


def _outside_quotes(text, i):
    return text[:i].count("'") % 2 == 0 and text[:i].count('"') % 2 == 0


def _no_redirects(cmd):
    return REDIRECT.sub(lambda m: "" if _outside_quotes(cmd, m.start()) else m.group(0), cmd).strip()


def masks_status(cmd):
    """True if the command's own exit status is hidden by a pipe or a trailing echo, `|| true` and the like."""
    cmd = (cmd or "").strip()
    return _no_redirects(cmd) != bare(cmd)


def masked_failure(cmd, output):
    """A short failure signature if this successful call hid an environment failure of its command, else None."""
    prog = program(bare(cmd)).rsplit("/", 1)[-1].lower()
    if not masks_status(cmd) or not prog or prog in PROBES:
        return None
    lines = [l.strip() for l in (output or "").splitlines() if l.strip()]
    if "$?" in cmd and lines:  # `cmd; echo "exit: $?"` prints the real status: believe it
        status = re.findall(r"\d+", lines[-1])
        if status and int(status[-1]) == 0:
            return None
    for line in lines:
        if not NEVER_RAN.search(line) or re.search(r"\bwarn", line, re.I):
            continue
        # The line must be the tool or the shell reporting, not output that merely mentions an error
        # (`git log | head` showing a commit titled "Fix command not found").
        first = line.split()[0].rstrip(":").rsplit("/", 1)[-1].lower()
        if first in SPEAKERS | {prog}:
            return line[:160]
    return None


EVERYWHERE = re.compile(r"\b(all|every|everywhere|anywhere|project-wide|whole|entire|throughout|across the)\b", re.I)
LIMITED = re.compile(r"\b(only|just|except|unless|here)\b|\b(this|that|these|those) "
                     r"(file|folder|directory|dir|module|package|page|component|part|area|service)s?\b|"
                     # "in the frontend", "in all templates": a place in their own words, which the folder may be
                     r"\b(in|inside|within|under)\s+(the|our|this|that|all|every)\s+"
                     r"(?!(?:whole\s+|entire\s+)?(?:project|repo|repository|codebase|code\s?base)\b)\w+", re.I)
GENERIC_FOLDERS = {"src", "lib", "libs", "app", "apps", "pkg", "packages", "source", "main", "code"}


def _flat(text):
    """Lower case, no quote marks or backticks, single spaces: to compare what was said with what was filed."""
    return re.sub(r"\s+", " ", re.sub(r"[`'\"\u2018\u2019\u201c\u201d]", "", (text or "").lower())).strip()


def unsaid(text, quote, said):
    """The things a rule names in backticks that the user never wrote in this session (`said`: their
    prompts). Any at all means Claude worked the rule out itself: someone who only asked "what do I run
    before committing?" did not decide `make verify`. Empty when their own words back the rule: the quote
    is theirs and reads like a decision, even if Claude then spelled "the linter" as `make lint`."""
    heard, q = _flat("\n".join(said)), _flat(quote)
    words = q.split()
    theirs = bool(q) and (q in heard or (len(words) >= 4 and sum(w in heard for w in words) >= 0.85 * len(words)))
    if theirs and score(quote):
        return []
    return [t for t in dict.fromkeys(re.findall(r"`([^`]+)`", text)) if _flat(t).rstrip("/") not in heard]


def place_words(glob):
    """The words of a path glob that name a place: `src/billing/**` -> ["billing"]."""
    return [w.rstrip("s") for w in re.findall(r"[a-z0-9]{3,}", re.sub(r"\*+\.\w+$", "", glob.lower()))
            if w not in GENERIC_FOLDERS]


def unnamed_paths(text, quote, paths):
    """The path scopes that neither the rule nor the quoted words name, when those words speak of
    everything ("all money amounts are integer cents"): such a scope came from the file being worked on,
    not from what was said. Empty as soon as the words limit the rule in any way ("only", "in the frontend"):
    the folder may well be what they meant by it."""
    words = (text + " " + quote).lower()
    if not EVERYWHERE.search(words) or LIMITED.search(words):
        return []
    return [g for g in paths if place_words(g) and not any(w in words for w in place_words(g))]


def score(prompt):
    """"strong" when a prompt probably holds a decision, rule or correction; "weak" when it might; else None.
    Only strong makes the Stop hook ask; weak only adds a hint, since one-off asks say "don't" too."""
    if not prompt or SMALL_TALK.match(prompt) and len(prompt) < 40:
        return None
    if STRONG.search(prompt) or (WEAK.search(prompt) and OURS.search(prompt)):
        return "strong"
    return "weak" if WEAK.search(prompt) else None


def _term(t):
    return t.strip("`").strip().lower().rstrip(".,;:!?")


def negated(text):
    return {_term(m.group(2)) for m in NEG.finditer(text) if _term(m.group(2)) not in VERBS | STOP}


def positive(text):
    neg = negated(text)
    return {t for t in (_term(m.group(1)) for m in POS.finditer(text)) if t not in neg and t not in VERBS | STOP}


def choice(text):
    """("pnpm", "npm") for "Use pnpm, not npm"; None if the text is not a choice between two things."""
    pos, neg = positive(text), negated(text)
    if pos and neg:
        return sorted(pos, key=lambda t: (" " not in t and "`" + t + "`" not in text.lower(), t))[0], sorted(neg)[0]
    return None


def kept_off(text):
    """The backticked things a rule says to keep your hands off: "never edit `config/prod.yml`" ->
    {"config/prod.yml"}. Unlike the `npm` of "use pnpm, not npm", such a thing is what the rule is about."""
    return {_term(m.group(2)) for m in NEG.finditer(text) if m.group(2).startswith("`") and OFF_VERB.search(m.group(1))}


def path_like(span):
    return " " not in span and not any(c in span for c in "*?[]{}$<>") and (
        "/" in span or bool(re.search(r"\.[a-z0-9]{1,5}$", span))) and not span.startswith(("http", "-"))


def anchors(text):
    """Things in the text that must exist for it to stay true: paths, package scripts, make targets.
    Something the rule tells you not to use is no anchor; a file it tells you not to edit is."""
    out, neg, off = [], negated(text), kept_off(text)
    for span in re.findall(r"`([^`]+)`", text):
        span = span.strip()
        if span.lower() in neg and not (span.lower().rstrip(".,;:!?") in off and path_like(span)):
            continue
        m = re.match(r"^(?:npm|pnpm|yarn|bun)\s+(?:run\s+)?([\w:.-]+)$", span)
        if m and m.group(1) not in {"install", "i", "ci", "add", "remove", "exec", "dlx", "x"}:
            out.append({"type": "script", "value": m.group(1)})
            continue
        m = re.match(r"^make\s+([\w.-]+)$", span)
        if m:
            out.append({"type": "make", "value": m.group(1)})
            continue
        if path_like(span):
            out.append({"type": "path", "value": span.rstrip("/")})
    return out


def phrase_pattern(phrase):
    """Regex for a command phrase at a command position, so `grep npm x` or `pnpm` don't match `npm`."""
    words = [re.escape(w) for w in phrase.split()]
    return (r"(?:^|[;&|(]\s*|\b(?:sudo|exec|xargs|then|do|env)\s+)(?:[A-Za-z_]\w*=\S*\s+)*"
            + r"\s+".join(words) + r"(?=$|[\s;&|)])")


def derive_guard(text, scope):
    """A narrow guard for rules that forbid something, or None."""
    if HANDS_OFF.search(text):
        named = [a["value"] for a in anchors(text) if a["type"] == "path"]
        # "never edit `a.py`, change `b.py` instead": the file to keep off is the one after the verb
        paths = scope.get("paths") or [p for p in named if p.lower() in kept_off(text)] or named
        if paths:
            return {"tools": ["Edit", "Write", "MultiEdit", "NotebookEdit"], "paths": paths}
    ticked = [_term(m.group(2)) for m in NEG.finditer(text) if m.group(2).startswith("`")]
    pair = choice(text)
    target = ticked[0] if ticked else (pair[1] if pair and re.match(r"^[a-z][\w.-]*$", pair[1]) else None)
    if not target:
        return None
    return {"tools": ["Bash"], "pattern": phrase_pattern(target), "blocks": target,
            "alternative": pair[0] if pair else None}


def parse_failure(error):
    """(exit code or None, short signature) from PostToolUseFailure's merged `error` string."""
    lines = [l.strip() for l in (error or "").splitlines() if l.strip()]
    code = None
    if lines and lines[0].lower().startswith("exit code"):
        try:
            code = int(lines[0].split()[-1])
        except ValueError:
            pass
        lines = lines[1:]
    hits = [l for l in lines if ENV_FAILURE.search(l)]
    sig = (hits or lines or [""])[0]
    return code, sig[:160]


def words(cmd):
    try:
        toks = shlex.split(cmd)
    except ValueError:
        toks = cmd.split()
    return toks


def program(cmd):
    toks = [t for t in words(cmd) if "=" not in t or t.startswith("-")]
    return toks[0] if toks else ""


def key_words(cmd):
    out = set()
    for w in words(cmd)[1:]:
        if w.startswith("-") or "/" in w:
            continue
        out |= {p for p in re.split(r"[:._-]", w.lower()) if len(p) >= 3 and p not in {"run", "exec", "npx"}}
    return out


def is_env_failure(code, sig):
    return code == 127 or bool(ENV_FAILURE.search(sig or ""))


def fixes(failed, worked):
    """Does `worked` look like the fix for `failed` (same job, different command)?"""
    if failed.strip() == worked.strip() or program(worked) in PROBES or program(failed) in PROBES or \
            ours(program(worked)) or ours(program(failed)):
        return False
    return bool(key_words(failed) & key_words(worked)) or (
        program(failed) == program(worked) and key_words(failed) != key_words(worked))


def short(cmd, n=2):
    """The first n words of a command, the part a lesson and its guard are about."""
    toks = [t for t in words(cmd) if not t.startswith("-")]
    return " ".join(toks[:n])


def unsafe_shell(cmd):
    """True if the command does more than run one program: chaining, pipes or substitution outside single quotes."""
    q, i = None, 0
    while i < len(cmd):
        c = cmd[i]
        i += 1
        if q == "'":
            q = None if c == "'" else q
            continue
        if c == "\\":
            i += 1  # escaped character, outside single quotes
        elif c == "'" and q is None:
            q = "'"
        elif c == '"':
            q = None if q == '"' else '"'
        elif c == "`" or (c == "$" and cmd[i:i + 1] == "("):
            return True
        elif q is None and c in ";&|<>\n":
            return True
    return False
