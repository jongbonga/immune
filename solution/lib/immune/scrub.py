"""The secret membrane. Every string Immune writes to disk passes through scrub() first.

Order: values found in the project's .env* files (replaced by their own name), private key blocks,
known key shapes, KEY=value assignments with secret-looking names, then high-entropy tokens.
Each hit becomes <secret:NAME>. The original value is never kept anywhere.
"""
import math
import os
import re

PATTERNS = [
    ("private-key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?(-----END [A-Z ]*PRIVATE KEY-----|$)")),
    ("aws-key", re.compile(r"\b(AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("github-token", re.compile(r"\b(gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,})")),
    ("stripe-key", re.compile(r"\b[rsp]k_(live|test)_[A-Za-z0-9]{10,}")),
    ("anthropic-key", re.compile(r"\bsk-ant-[A-Za-z0-9_-]{20,}")),
    ("openai-key", re.compile(r"\bsk-[A-Za-z0-9_-]{20,}")),
    ("npm-token", re.compile(r"\bnpm_[A-Za-z0-9]{30,}")),
    ("slack-token", re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}")),
    ("google-key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}")),
]
URL_CREDS = re.compile(r"([a-z][a-z0-9+.-]*://[^/\s:@]+:)([^/\s@]+)(@)")
BEARER = re.compile(r"\b([Bb]earer\s+)([A-Za-z0-9._~+/-]{20,}=*)")
ASSIGN = re.compile(
    r"(?i)(?<!<)\b([A-Z0-9_.-]*(?:secret|token|passw(?:or)?d|pwd|api[_-]?key|private[_-]?key|access[_-]?key|credential|auth)[A-Z0-9_.-]*)"
    r"(\s*[:=]\s*)([\"']?)([^\s\"'<>,;]{4,})\3"
)
TOKEN = re.compile(r"[A-Za-z0-9+_=-]{24,}")
HEX_OR_UUID = re.compile(r"^([0-9a-f]{7,64}|[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})$", re.I)
TRIVIAL = {"true", "false", "null", "none", "yes", "no", "localhost", "development", "production", "test"}


def entropy(s):
    return -sum(s.count(c) / len(s) * math.log2(s.count(c) / len(s)) for c in set(s))


def looks_random(tok):
    if HEX_OR_UUID.match(tok) or "<secret:" in tok:
        return False
    mixed = any(c.isdigit() for c in tok) and any(c.isupper() for c in tok) and any(c.islower() for c in tok)
    return mixed and entropy(tok) >= 4.0


def env_values(project):
    """{value: NAME} for every non-trivial value in the project's .env* files (examples skipped)."""
    found = {}
    if not project or not os.path.isdir(project):
        return found
    for name in os.listdir(project):
        if not name.startswith(".env") or name.endswith((".example", ".sample", ".template")):
            continue
        try:
            with open(os.path.join(project, name), encoding="utf-8", errors="replace") as f:
                lines = f.read().splitlines()
        except OSError:
            continue
        for line in lines:
            line = line.strip()
            if line.startswith("export "):
                line = line[7:]
            if "=" not in line or line.startswith("#"):
                continue
            key, val = line.split("=", 1)
            val = val.strip().strip("\"'")
            key = key.strip()
            if len(val) < 6 or val.isdigit() or val.lower() in TRIVIAL:
                continue
            secret_name = re.search(r"(?i)secret|token|pass|key|auth|credential|private|dsn|cookie|session|salt", key)
            key_shaped = len(val) >= 16 or (len(val) >= 8 and any(c.isdigit() for c in val)) or looks_random(val)
            if secret_name or key_shaped or "://" in val:
                found[val] = key
    return found


def scrub(text, env=None):
    if not isinstance(text, str) or not text:
        return text
    for val in sorted(env or {}, key=len, reverse=True):
        text = re.sub(r"(?<![A-Za-z0-9])" + re.escape(val) + r"(?![A-Za-z0-9])", "<secret:%s>" % env[val], text)
    for name, rx in PATTERNS:
        text = rx.sub("<secret:%s>" % name, text)
    text = URL_CREDS.sub(lambda m: m.group(1) + "<secret:url-password>" + m.group(3), text)
    text = BEARER.sub(lambda m: m.group(1) + "<secret:bearer>", text)
    text = ASSIGN.sub(assignment, text)
    text = TOKEN.sub(lambda m: "<secret:high-entropy>" if looks_random(m.group(0)) else m.group(0), text)
    home = os.path.expanduser("~")
    return text.replace(home + "/", "~/") if len(home) > 1 else text


def assignment(m):
    """NAME=value is redacted; prose like "token: refresh" only when the value looks like a secret."""
    name, sep, quote, value = m.groups()
    if value.startswith("<secret:") or value.lower() in TRIVIAL:
        return m.group(0)
    env_like = "=" in sep or "_" in name or name.isupper() or quote
    secretish = len(value) >= 8 and any(c.isdigit() for c in value) and any(c.isalpha() for c in value)
    if not (env_like or secretish or looks_random(value)):
        return m.group(0)
    return name + sep + "<secret:%s>" % name


def scrub_obj(obj, env=None):
    """Scrub every string inside a JSON-like value (keys stay as they are)."""
    if isinstance(obj, str):
        return scrub(obj, env)
    if isinstance(obj, list):
        return [scrub_obj(v, env) for v in obj]
    if isinstance(obj, dict):
        return {k: scrub_obj(v, env) for k, v in obj.items()}
    return obj
