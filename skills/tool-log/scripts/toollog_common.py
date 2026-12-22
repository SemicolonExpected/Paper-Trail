"""ToolLog shared settings and helpers (imported by the other scripts)."""
import datetime, hashlib, json, os, re
from zoneinfo import ZoneInfo

SCHEMA = 1
LOG_DIR = os.environ.get("TOOLLOG_DIR", "Logs")
AGENT = os.environ.get("TOOLLOG_AGENT", "ClaudeCode")      # product, no spaces or dashes
SESSION = os.environ.get("TOOLLOG_SESSION", "session")     # channel / project / session name
ROLE = os.environ.get("TOOLLOG_ROLE", "main")              # main, child, grandchild, ...
TZ = os.environ.get("TOOLLOG_TZ", "")                      # IANA zone, e.g. America/New_York
MAX_INLINE = int(os.environ.get("TOOLLOG_MAX_INLINE", "1000000"))  # chars; bigger outputs go to a side file
REDACT = os.environ.get("TOOLLOG_REDACT", "0") == "1"   # the user chooses at install; off = logs untouched
# Where exports go: the folder the user can open without asking the agent (set at install); default: the folder holding Logs
EXPORT_DIR = os.environ.get("TOOLLOG_EXPORT_DIR") or os.path.dirname(os.path.abspath(LOG_DIR))

SECRET_PATTERNS = [  # (pattern, replacement)
    (r"sk-[A-Za-z0-9_\-]{16,}", "[redacted]"),
    (r"gh[pousr]_[A-Za-z0-9]{20,}", "[redacted]"),
    (r"github_pat_[A-Za-z0-9_]{20,}", "[redacted]"),
    (r"xox[abposr]-[A-Za-z0-9\-]{10,}", "[redacted]"),
    (r"AKIA[0-9A-Z]{16}", "[redacted]"),
    (r"AIza[0-9A-Za-z_\-]{35}", "[redacted]"),
    (r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----", "[redacted]"),
    (r"(?i)(bearer )[A-Za-z0-9._\-]{20,}", r"\1[redacted]"),
    (r"(?i)((?:password|passwd|secret|token|api_key|apikey)[\"']?\s*[:=]\s*[\"']?)[^\s\"',;]{6,}", r"\1[redacted]"),
]

def wants_help(args):
    """help, --help, -- help, —help or — help (every command takes these)."""
    return "".join(args).replace(" ", "") in ("help", "--help", "—help")

def slug(s):
    return re.sub(r"[\s/\\]+", "-", str(s).strip()).lower()

def now():
    return datetime.datetime.now(ZoneInfo(TZ)) if TZ else datetime.datetime.now().astimezone()

def redact(text):
    if not REDACT or not isinstance(text, str):
        return text
    for p, r in SECRET_PATTERNS:
        text = re.sub(p, r, text)
    return text

def as_text(v):
    if v is None:
        return ""
    if isinstance(v, str):
        return v
    if isinstance(v, dict) and ("stdout" in v or "stderr" in v):
        return "\n".join(p for p in (v.get("stdout") or "", v.get("stderr") or "") if p)
    return json.dumps(v, ensure_ascii=False)

def day_path(t):
    """One file per agent per day. Each agent (a thread too) writes in its own Logs folder, so it is the only writer."""
    month = os.path.join(LOG_DIR, f"{t:%Y-%m}")
    return month, os.path.join(month, f"{t:%Y%m%d}_{AGENT}_{slug(SESSION)}.jsonl")

def write_entry(entry, sess_id):
    """Append one JSON line in a single write, so same-machine writers never interleave."""
    t = now()
    month, path = day_path(t)
    os.makedirs(month, exist_ok=True)
    entry.setdefault("id", hashlib.sha1(json.dumps(entry, sort_keys=True).encode()).hexdigest()[:16])
    out = entry.get("output")
    if isinstance(out, str) and len(out) > MAX_INLINE:
        side = os.path.join(month, "outputs")
        os.makedirs(side, exist_ok=True)
        fn = os.path.join(side, f"{t:%Y%m%d}_{entry['id']}_{entry.get('event','')}.txt")
        with open(fn, "w", encoding="utf-8") as f:
            f.write(out)
        entry["output"] = None
        entry["output_file"] = os.path.relpath(fn, LOG_DIR)
    entry.update({
        "v": SCHEMA,
        "ts_utc": t.astimezone(datetime.timezone.utc).isoformat(timespec="milliseconds"),
        "ts_local": t.isoformat(sep=" ", timespec="seconds"),
        "agent": AGENT, "session": SESSION, "role": ROLE, "redaction": REDACT,
        "sess_id": "" if ROLE == "main" else (sess_id or ""),
    })
    line = json.dumps(entry, ensure_ascii=False) + "\n"
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
    try:
        os.write(fd, line.encode("utf-8"))
    finally:
        os.close(fd)
    return path
