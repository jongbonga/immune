"""Tidy the ledger: expiry, staleness, overrule, merge, in-place edits, render.

Spike (claude -p, 2.1.x): SessionEnd is cancelled about a second in, even with "timeout": 60, so
nothing here relies on it. dream() is fast and idempotent and runs at Stop, at SessionStart (catch-up),
after git commands and after edits to package.json or a Makefile.

Overrule (newest wins, the old one is marked overruled):
- same non-empty topic, or the new one names the old id in `overrules`;
- a stale ruling is overruled by the ruling that names it in `overrules` (the replacement Claude or the
  user filed), so a stale line adopted from CLAUDE.md is replaced in place instead of staying next to it;
- or the new one is a choice "use X, not Y" and the old one says to use Y (same or wider scope).
Merge: near-duplicates with the same scope keep the oldest (its who/when stand); the others retire.
A lesson Immune learned from a failure and its fix, filed again by Claude in its own words ("to validate, run
`pnpm validate:data`, there is no `pnpm validate`"), is one rule too: the lesson stays, with its reason and guard.
"""
import difflib
import re

from . import adopt, expiry, ledger, render, sense


def norm(text):
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", " ", text.lower())).strip()


def same_scope(a, b):
    return all(sorted(a["scope"][k]) == sorted(b["scope"][k]) for k in ledger.SCOPE_KEYS)


def wider_or_same(old, new):
    return not any(old["scope"].values()) or same_scope(old, new)


def overrules(new, old):
    if old["id"] in (new.get("overrules") or []):
        return True
    if new.get("topic") and new.get("topic") == old.get("topic") and wider_or_same(old, new):
        return True
    pair = sense.choice(new["text"])
    if pair and wider_or_same(old, new) and sense.choice(old["text"]) != pair:
        return pair[1] in sense.positive(old["text"]) and pair[1] not in sense.negated(old["text"])
    return False


def duplicate(a, b):
    if not same_scope(a, b) or sense.choice(a["text"]) != sense.choice(b["text"]):
        return False
    x, y = norm(a["text"]), norm(b["text"])
    if x == y:
        return True
    wx, wy = set(x.split()), set(y.split())
    return len(wx & wy) / max(1, len(wx | wy)) >= 0.8 or difflib.SequenceMatcher(None, x, y).ratio() >= 0.9


def relearned(lesson, new):
    """`new` is Claude writing down again what Immune already learned as `lesson`: it names both the command
    that works and the one that fails. Something a person said is never folded away like this."""
    if lesson.get("kind") != "antibody" or new.get("kind") == "antibody" or \
            not re.match(r"\s*claude\b", new.get("who") or "", re.I):
        return False
    ticks = lambda r: {re.sub(r"\s+", " ", t.strip().lower()) for t in re.findall(r"`([^`]+)`", r["text"])}
    pair = ticks(lesson)
    return len(pair) == 2 and pair <= ticks(new)


def consolidate(project):
    rulings = [r for r in ledger.load(project).values() if r["status"] == "active"]
    rulings.sort(key=lambda r: r["when"])  # stable: ledger order breaks ties
    snaps, done = [], set()
    for i, old in enumerate(rulings):
        for new in rulings[i + 1:]:
            if old["id"] in done or new["id"] in done:
                continue
            if (duplicate(old, new) or relearned(old, new)) and old["id"] not in (new.get("overrules") or []):
                snaps.append(dict(new, status="retired", merged=True, overruled_by=old["id"]))
                snaps.append(dict(old, hits=old.get("hits", 0) + new.get("hits", 0) + 1))
                done.add(new["id"])
            elif overrules(new, old):
                snaps.append(dict(old, status="overruled", overruled_by=new["id"]))
                snaps.append(dict(new, overrules=sorted(set(new.get("overrules") or []) | {old["id"]})))
                done.add(old["id"])
    everything = ledger.load(project)
    for new in rulings:
        for old in (everything.get(i) for i in new.get("overrules") or []):
            if old and old["status"] == "stale":
                snaps.append(dict(old, status="overruled", overruled_by=new["id"]))
    # Later snapshots of the same id must carry earlier changes too.
    latest = {}
    for s in snaps:
        latest[s["id"]] = dict(latest.get(s["id"], {}), **s)
    if latest:
        ledger.append(project, *latest.values())
    return len(latest)


def dream(project, session_id=None, adopt_first=False):
    """One pass. Returns notes worth telling Claude (expired, stale, updated)."""
    if adopt_first:
        adopt.adopt(project, session_id)
    snaps, notes = expiry.check(project, list(ledger.load(project).values()))
    if snaps:
        ledger.append(project, *snaps)
    consolidate(project)
    adopt.apply(project)
    render.render(project)
    return notes
