"""The ledger: .immune/ledger.jsonl in the project. Append-only.

Each line is a full snapshot of one ruling; the last line for an id wins. Changing a ruling
(a status change, a violation) means appending a new snapshot, never editing an old line.
Writes take a lock and go through a temp file + rename, because hooks for different events can
run at the same time. Everything is scrubbed before it is written.

Also here: the per-session state file and the capped events file, which use the same lock.
"""
import contextlib
import datetime
import fcntl
import hashlib
import json
import os

from .scrub import env_values, scrub_obj

KINDS = ("decision", "rule", "lesson", "antibody")
STATUSES = ("active", "stale", "expired", "overruled", "retired")
SCOPE_KEYS = ("paths", "tasks", "tools")
EVENTS_CAP = 200


def now():
    """UTC time as ISO text. IMMUNE_NOW fakes the clock (tests)."""
    fake = os.environ.get("IMMUNE_NOW")
    if fake:
        return fake if "T" in fake else fake + "T00:00:00Z"
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def find_project(start=None):
    """CLAUDE_PROJECT_DIR, else the nearest folder up from start holding .immune or .git."""
    if os.environ.get("CLAUDE_PROJECT_DIR"):
        return os.environ["CLAUDE_PROJECT_DIR"]
    start = os.path.abspath(start or os.getcwd())
    d = start
    while True:
        if os.path.exists(os.path.join(d, ".immune")) or os.path.exists(os.path.join(d, ".git")):
            return d
        if os.path.dirname(d) == d:
            return start
        d = os.path.dirname(d)


def home(project):
    return os.path.join(project, ".immune")


def path(project):
    return os.path.join(home(project), "ledger.jsonl")


def validate(r):
    """Return a list of problems; an empty list means the ruling may be written."""
    errs = [f"missing {k}" for k in ("text", "why", "who", "when") if not str(r.get(k) or "").strip()]
    src = r.get("source")
    if not isinstance(src, dict) or not src.get("session") or not src.get("quote"):
        errs.append("source needs session and quote")
    scope = r.get("scope")
    if not isinstance(scope, dict) or any(not isinstance(scope.get(k), list) for k in SCOPE_KEYS):
        errs.append("scope needs paths, tasks and tools lists")
    if r.get("kind") not in KINDS:
        errs.append(f"kind must be one of {', '.join(KINDS)}")
    if r.get("status") not in STATUSES:
        errs.append(f"status must be one of {', '.join(STATUSES)}")
    return errs


def new(text, why, who, source, scope, **fields):
    """A ruling with every field filled in; validate() still decides if it is acceptable."""
    when = fields.pop("when", None) or now()
    r = {
        "id": "r-" + hashlib.sha1(f"{text}|{when}|{source.get('quote')}".encode()).hexdigest()[:8],
        "kind": "rule", "topic": "", "text": text, "why": why, "who": who, "when": when,
        "source": source, "scope": scope, "expires": {"type": "never", "arg": None},
        "anchors": [], "guard": None, "status": "active", "hits": 0, "violations": 0,
        "overrules": [], "overruled_by": None, "proof": None,
    }
    r.update(fields)
    return r


@contextlib.contextmanager
def locked(project):
    os.makedirs(home(project), exist_ok=True)
    with open(os.path.join(home(project), "ledger.lock"), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def write_atomic(target, text):
    tmp = f"{target}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, target)


def read(target):
    if not os.path.exists(target):
        return ""
    with open(target, encoding="utf-8") as f:
        return f.read()


def _append_lines(target, lines):
    old = read(target)
    if old and not old.endswith("\n"):
        old += "\n"
    write_atomic(target, old + "".join(line + "\n" for line in lines))


def append(project, *rulings):
    """Scrub, validate and append ruling snapshots. Raises ValueError if any is rejected."""
    env = env_values(project)
    clean = [scrub_obj(r, env) for r in rulings]
    for r in clean:
        errs = validate(r)
        if errs:
            raise ValueError("ruling rejected: " + "; ".join(errs))
    with locked(project):
        _append_lines(path(project), [json.dumps(r, ensure_ascii=False, sort_keys=True) for r in clean])
    return clean[0] if len(clean) == 1 else clean


def update(project, rid, **changes):
    """Append a new snapshot of ruling rid with changes applied."""
    r = load(project).get(rid)
    if r is None:
        return None
    r.update(changes)
    return append(project, r)


def load(project):
    """{id: latest snapshot}, in first-seen order. Unreadable lines are skipped."""
    out = {}
    for line in read(path(project)).splitlines():
        try:
            r = json.loads(line)
            out[r["id"]] = r
        except (ValueError, KeyError, TypeError):
            continue
    return out


def active(project):
    return [r for r in load(project).values() if r["status"] == "active"]


# Session state: what was injected, what is pending, the Bash call counter.

def _session_file(project, sid):
    safe = "".join(c for c in (sid or "none") if c.isalnum() or c in "-_")[:64] or "none"
    return os.path.join(home(project), "sessions", safe + ".json")


def session(project, sid):
    try:
        return json.loads(read(_session_file(project, sid)) or "{}")
    except ValueError:
        return {}


def save_session(project, sid, state):
    target = _session_file(project, sid)
    os.makedirs(os.path.dirname(target), exist_ok=True)
    with locked(project):
        write_atomic(target, json.dumps(scrub_obj(state, env_values(project)), sort_keys=True))


# Events: scrubbed, capped record of failures (and what fixed them).

def events_path(project):
    return os.path.join(home(project), "events.jsonl")


def add_event(project, event):
    event = scrub_obj(event, env_values(project))
    with locked(project):
        lines = read(events_path(project)).splitlines()[-(EVENTS_CAP - 1):]
        write_atomic(events_path(project), "".join(l + "\n" for l in lines + [json.dumps(event, sort_keys=True)]))


def events(project):
    out = []
    for line in read(events_path(project)).splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out
