"""The ledger: .immune/ledger.jsonl in the project. Append-only.

Each line is a full snapshot of one ruling; the last line for an id wins. Changing a ruling
(a hit, a status change) means appending a new snapshot, never editing an old line.
Writes take a lock and go through a temp file + rename, because hooks for different events can
run at the same time. Everything is scrubbed before it is written.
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


def now():
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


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
        "id": "r-" + hashlib.sha1(f"{text}|{when}".encode()).hexdigest()[:8],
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


def append(project, ruling):
    """Scrub, validate and append one ruling snapshot. Raises ValueError if it is rejected."""
    ruling = scrub_obj(ruling, env_values(project))
    errs = validate(ruling)
    if errs:
        raise ValueError("ruling rejected: " + "; ".join(errs))
    with locked(project):
        old = open(path(project), encoding="utf-8").read() if os.path.exists(path(project)) else ""
        if old and not old.endswith("\n"):
            old += "\n"
        write_atomic(path(project), old + json.dumps(ruling, ensure_ascii=False, sort_keys=True) + "\n")
    return ruling


def load(project):
    """{id: latest snapshot}, in first-seen order. Unreadable lines are skipped."""
    out = {}
    if not os.path.exists(path(project)):
        return out
    for line in open(path(project), encoding="utf-8"):
        try:
            r = json.loads(line)
            out[r["id"]] = r
        except (ValueError, KeyError, TypeError):
            continue
    return out
