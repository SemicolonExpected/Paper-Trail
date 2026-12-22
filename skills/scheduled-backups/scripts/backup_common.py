"""scheduled-backups: settings and helpers, imported only by this skill's own scripts.

Layout once installed:
  <home>/AgentSettings/scheduled-backups/  .env (defaults), scripts/, .state/
      batches/<name>/  batch.env (overrides), MANIFEST (append-only list of paths),
                       preprocess.md (optional steps for the agent), scripts/ (optional preprocess / backup scripts)
  <home>/Logs/Backups/YYYY-MM/yyyymmdd_backups.log"""
import datetime, fnmatch, glob, hashlib, json, os, re, time
from zoneinfo import ZoneInfo

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL_DIR = os.path.dirname(HERE)

def read_env(path):
    vals = {}
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    v = v.strip()
                    if len(v) >= 2 and v[0] == v[-1] and v[0] in "'\"":   # one pair of surrounding quotes
                        v = v[1:-1]
                    vals[k.strip()] = v
    return vals

ENV_FILE = os.environ.get("BACKUP_ENV") or os.path.join(SKILL_DIR, ".env")
CFG = read_env(ENV_FILE)
CFG.update({k: v for k, v in os.environ.items() if k.startswith("BACKUP_") or k in ("AGENT_SETTINGS_DIR", "AGENT_HOME")})
def cfg(key, default=""):
    return CFG.get(key, default)

SETTINGS_DIR = os.path.abspath(cfg("AGENT_SETTINGS_DIR", os.path.dirname(SKILL_DIR)))
HOME_DIR = os.path.abspath(cfg("AGENT_HOME", os.path.dirname(SETTINGS_DIR)))
BATCHES = os.path.join(SKILL_DIR, "batches")
STATE = os.path.join(SKILL_DIR, ".state")
LOG_DIR = os.path.abspath(cfg("BACKUP_LOG_DIR", os.path.join(HOME_DIR, "Logs", "Backups")))
TZ = cfg("BACKUP_TZ", "")
TEXT_LIMIT = 5_000_000      # bigger files aren't scanned for secrets

SECRET_PATTERNS = [  # same list as ToolLog's, copied so the skills stay independent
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

def redact(text):
    for p, r in SECRET_PATTERNS:
        text = re.sub(p, r, text)
    return text

def now():
    return datetime.datetime.now(ZoneInfo(TZ)) if TZ else datetime.datetime.now().astimezone()

def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()

def append_line(path, line):
    """Append one line with a single write, without reading the file."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
    try:
        os.write(fd, (line.rstrip("\n") + "\n").encode("utf-8"))
    finally:
        os.close(fd)

def batch_names():
    if not os.path.isdir(BATCHES):
        return []
    return sorted(n for n in os.listdir(BATCHES) if os.path.isfile(os.path.join(BATCHES, n, "batch.env")))

def batch(name):
    """A batch's settings: its batch.env over the skill's defaults."""
    d = os.path.join(BATCHES, name)
    b = read_env(os.path.join(d, "batch.env"))
    def get(k, default=""):
        return b.get(k, cfg("BACKUP_DEFAULT_" + k, default))
    manifests = [os.path.join(d, "MANIFEST")] + [os.path.expanduser(m) for m in b.get("MANIFEST", "").split(os.pathsep) if m]
    return {
        "name": name, "dir": d, "manifests": manifests,
        "method": get("METHOD", "copy"),                      # copy | command
        "dest": os.path.expanduser(get("DEST", "")),
        "command": get("COMMAND", ""),                        # for method command; gets BACKUP_STAGING etc.
        "schedule": get("SCHEDULE", "weekly"),                # daily | weekly | monthly | every <N>h | every <N>d | manual
        "keep": int(get("KEEP", "8")),                        # copy method: run folders kept at dest
        "verify": get("VERIFY", "1") == "1",
        # Redacted unless this batch (or the defaults) says 0, which the user has to ask for in so many words.
        "redact": b.get("REDACT", cfg("BACKUP_REDACT", "1")) != "0",
        "preprocess": b.get("PREPROCESS", ""),                # a script in the batch's scripts/ folder, run first
        "agent_steps": os.path.join(d, "preprocess.md") if os.path.exists(os.path.join(d, "preprocess.md")) else "",
        "note": b.get("NOTE", ""),
    }

def manifest_entries(b):
    """(path, raw) pairs from the batch's manifests: duplicates dropped, comments skipped.
    A line 'raw: <path>' holds copies that can't be redacted (like file-changelog's snapshot store);
    it is backed up only when the batch is unredacted."""
    seen, out = set(), []
    for m in b["manifests"]:
        if not os.path.exists(m):
            continue
        with open(m, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                raw = line.startswith("raw:")
                p = os.path.expanduser(line[4:].strip() if raw else line)
                if p not in seen:
                    seen.add(p); out.append((p, raw))
    return out

def expand(path):
    """Files under a manifest entry: a file, a folder (walked), or a glob."""
    hits = glob.glob(path, recursive=True) if any(c in path for c in "*?[") else ([path] if os.path.exists(path) else [])
    for h in hits:
        if os.path.isdir(h):
            for dirpath, dirnames, filenames in os.walk(h):
                for fn in filenames:
                    yield os.path.join(dirpath, fn)
        elif os.path.isfile(h):
            yield h

PERIODS = {"daily": 86400, "weekly": 7 * 86400, "monthly": 30 * 86400}

def period(schedule):
    s = schedule.strip().lower()
    if s in PERIODS:
        return PERIODS[s]
    m = re.match(r"^every\s+(\d+)\s*([hd])$", s)
    if m:
        return int(m.group(1)) * (3600 if m.group(2) == "h" else 86400)
    return None      # manual, or not understood: never due by itself

def load_state(name):
    try:
        with open(os.path.join(STATE, name + ".json"), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}

def save_state(name, st):
    os.makedirs(STATE, exist_ok=True)
    tmp = os.path.join(STATE, f"{name}.json.tmp{os.getpid()}")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(st, f, indent=1)
    os.replace(tmp, os.path.join(STATE, name + ".json"))

def due(name):
    b, st = batch(name), load_state(name)
    p = period(b["schedule"])
    if p is None:
        return False
    if st.get("last_try") and st.get("last_status") != "ok" and time.time() - st["last_try"] < 3600:
        return False                    # failed less than an hour ago: don't retry on every start
    return time.time() - st.get("last_ok", 0) >= p
