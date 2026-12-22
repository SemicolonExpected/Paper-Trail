# scheduled-backups: scripts

The text of every script in `scripts/`, for when that folder is missing. Save each one into `AgentSettings/scheduled-backups/scripts/` under the name given, exactly as written.

`scripts/backup_admin.py`:

```python
#!/usr/bin/env python3
"""scheduled-backups setup and upkeep. Every check is scripted, so the agent only spends words when
something needs the user's answer.
backup_admin.py check              prints only what isn't ready: MISSING:, ASK: (a question, with its setting),
                                   TODO:. Nothing printed = ready. Exit 0 = ready, 10 = something to ask or do
backup_admin.py init               .env with defaults for unset settings, batches/, index line, start item (each once)
backup_admin.py set KEY=VALUE [...]           change default settings in .env
backup_admin.py new-batch <name> [--manifest <path>] [--note <text>]
                                   a batch folder: batch.env, MANIFEST, preprocess.md.example, scripts/.
                                   --manifest also reads another skill's MANIFEST (several: repeat it)
backup_admin.py add <batch> <path> [...]      append paths to the batch's MANIFEST (never reads it back)
backup_admin.py list               batches with method, schedule, last run and whether they are due"""
import datetime, os, re, subprocess, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import backup_common as bc

SKILL = "scheduled-backups"
DEFAULTS = [
    ("BACKUP_DEFAULT_METHOD", "copy", "copy = copy to a folder (a synced drive, a mounted disk); command = run your own backup command"),
    ("BACKUP_DEFAULT_DEST", "", "where backups go, for the copy method (each batch gets <dest>/<batch>/<date-time>/)"),
    ("BACKUP_DEFAULT_COMMAND", "", "for the command method: a shell command; it gets BACKUP_STAGING, BACKUP_BATCH, BACKUP_DEST"),
    ("BACKUP_DEFAULT_SCHEDULE", "weekly", "daily | weekly | monthly | every <N>h | every <N>d | manual"),
    ("BACKUP_DEFAULT_KEEP", "8", "copy method: how many dated backups to keep per batch"),
    ("BACKUP_DEFAULT_VERIFY", "1", "1 = compare checksums after copying"),
    ("BACKUP_REDACT", "1", "1 = take secrets out of text files in backups. Set 0 only if the user explicitly asks for unredacted backups"),
    ("BACKUP_TZ", "", "IANA time zone for log times and folder names; empty = the machine's"),
]
ASKED = {
    "BACKUP_DEFAULT_DEST": "Where should backups go? A folder path (for example a synced cloud folder or an external "
                           "disk), or say if you use a backup tool instead and I'll set up the command method",
}

def set_values(pairs):
    lines = open(bc.ENV_FILE, encoding="utf-8").read().splitlines() if os.path.exists(bc.ENV_FILE) else []
    for k, v in pairs.items():
        hit = False
        for i, l in enumerate(lines):
            if re.match(rf"^\s*{re.escape(k)}\s*=", l):
                lines[i], hit = f"{k}={v}", True
        if not hit:
            lines.append(f"{k}={v}")
    os.makedirs(os.path.dirname(bc.ENV_FILE), exist_ok=True)
    tmp = bc.ENV_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    os.replace(tmp, bc.ENV_FILE)

def startup_tool():
    p = os.path.join(bc.SETTINGS_DIR, "session-startup", "scripts", "startup_install.py")
    return p if os.path.exists(p) else None

def item_registered():
    d = os.path.join(bc.SETTINGS_DIR, "session-startup", "startup.d")
    return os.path.isdir(d) and any(n.endswith("-" + SKILL + ".sh") for n in os.listdir(d))

def check():
    out, code = [], 0
    if sys.version_info < (3, 9):
        out.append("MISSING: Python 3.9 or newer (required)"); code = 11
    vals = bc.read_env(bc.ENV_FILE)
    method = vals.get("BACKUP_DEFAULT_METHOD", "copy")
    for k, q in ASKED.items():
        if not vals.get(k) and not (k == "BACKUP_DEFAULT_DEST" and method == "command" and vals.get("BACKUP_DEFAULT_COMMAND")):
            out.append(f"ASK: {k}: {q}"); code = code or 10
    if not os.path.exists(bc.ENV_FILE):
        out.append("TODO: run backup_admin.py init"); code = code or 10
    if startup_tool() and not item_registered():
        out.append("TODO: start item not registered with session-startup (init does it)"); code = code or 10
    elif not startup_tool():
        out.append("TODO: no session-startup: run backup_run.py --due on a schedule some other way "
                   "(cron, Task Scheduler) with the user's yes, or at the start of each session"); code = code or 10
    for line in out:
        print(line)
    return code

def index_line(text):
    idx = os.path.join(bc.SETTINGS_DIR, "INDEX.md")
    try:
        fd = os.open(idx, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
        os.write(fd, b"# Agent settings index\n\nOne line per skill, added when it is installed (append-only, newest last).\n"
                     b"Each line: date, skill, what it does, where its settings and data are, its start item and\n"
                     b"backup batch, and how to turn it off.\n\n")
        os.close(fd)
    except FileExistsError:
        pass
    bc.append_line(idx, text)

ITEM = """#!/bin/bash
# timeout: 30
# after: 40-file-changelog.sh
# scheduled-backups' item for session-startup: reports failed backups, starts due ones in the background.
exec python3 -I "__BK_SCRIPTS__/backup_run.py" --start
"""

def init():
    os.makedirs(bc.BATCHES, exist_ok=True)
    os.makedirs(bc.STATE, exist_ok=True)
    vals = bc.read_env(bc.ENV_FILE)
    missing = [(k, v, c) for k, v, c in DEFAULTS if k not in vals]
    if missing:
        with open(bc.ENV_FILE, "a", encoding="utf-8") as f:
            if f.tell() == 0:
                f.write("# scheduled-backups defaults. A batch's batch.env overrides them for that batch "
                        "(same names without BACKUP_DEFAULT_).\n")
            for k, v, c in missing:
                f.write(f"# {c}\n{k}={v}\n")
    done = []
    marker = os.path.join(bc.SKILL_DIR, ".installed")
    if not os.path.exists(marker):
        index_line(f"- {bc.now():%Y-%m-%d} · scheduled-backups · backs up what each batch's MANIFEST lists, on a "
                   f"schedule, redacted unless you asked otherwise · settings {bc.SKILL_DIR} (.env defaults; "
                   f"batches/<name>/ with batch.env, MANIFEST, preprocess.md, scripts/) · logs {bc.LOG_DIR} · "
                   f"start item {'session-startup/startup.d/50-scheduled-backups.sh' if startup_tool() else 'none'} · "
                   "off: BACKUP_DEFAULT_SCHEDULE=manual, or rename the start item to end in .disabled")
        open(marker, "w").write(datetime.datetime.now().isoformat() + "\n")
        done.append("index line added")
    st = startup_tool()
    if st and not item_registered():
        where = subprocess.run([sys.executable, "-I", st, "route", SKILL], capture_output=True, text=True).stdout.strip()
        if where in ("session-startup", ""):
            tmp = os.path.join(bc.STATE, "50-scheduled-backups.sh")
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(ITEM.replace("__BK_SCRIPTS__", bc.HERE))
            r = subprocess.run([sys.executable, "-I", st, "register", tmp, "50-scheduled-backups.sh"], capture_output=True, text=True)
            os.remove(tmp)
            done.append(r.stdout.strip() or r.stderr.strip())
        else:
            print(f"ASK: START_ITEM: session-startup's routing says ask (or names {where}): where should the backup check run?")
    for d in done:
        print(d)
    return 0

def new_batch(name, manifests, note):
    if not re.match(r"^[\w\-]+$", name):
        print("batch names use letters, digits, - and _"); return 2
    d = os.path.join(bc.BATCHES, name)
    if os.path.exists(os.path.join(d, "batch.env")):
        print("exists: " + d); return 0
    os.makedirs(os.path.join(d, "scripts"), exist_ok=True)
    with open(os.path.join(d, "batch.env"), "w", encoding="utf-8") as f:
        f.write(f"# Batch {name}. Unset settings use the defaults in ../../.env (BACKUP_DEFAULT_<NAME>).\n"
                + (f"NOTE={note}\n" if note else "")
                + (f"# Other skills' MANIFEST files this batch also reads ({os.pathsep!r}-separated):\nMANIFEST={os.pathsep.join(manifests)}\n" if manifests else "")
                + "# METHOD=copy\n# DEST=\n# COMMAND=\n# SCHEDULE=weekly\n# KEEP=8\n"
                "# PREPROCESS=preprocess.sh   (a script in scripts/, run on the staging folder first; gets BACKUP_STAGING)\n"
                "# REDACT=0   (only if the user explicitly asked for unredacted backups of this batch)\n")
    bc.append_line(os.path.join(d, "MANIFEST"), f"# {name}: paths to back up, one per line (files, folders or globs). "
                   "Append-only; duplicates are fine. 'raw: <path>' = can't be redacted, only in unredacted backups.")
    with open(os.path.join(d, "preprocess.md.example"), "w", encoding="utf-8") as f:
        f.write("<!-- Rename to preprocess.md to make the agent do these steps before each backup of this batch\n"
                "(the batch then waits for the agent instead of running in the background). -->\n"
                "1. Example: export the current Google Sheet to CSV into a folder listed in MANIFEST.\n")
    print("batch ready: " + d)
    return 0

def listing():
    for n in bc.batch_names():
        b, st = bc.batch(n), bc.load_state(n)
        last = time.strftime("%Y-%m-%d %H:%M", time.localtime(st["last_ok"])) if st.get("last_ok") else "never"
        print(f"{n}: {b['method']} to {b['dest'] or b['command'] or '(not set)'}, {b['schedule']}, "
              f"{'redacted' if b['redact'] else 'UNREDACTED'}, last ok {last}"
              + (f", last try {st.get('last_status')}" if st.get("last_status") not in (None, "ok") else "")
              + (", due" if bc.due(n) else "") + (", needs the agent first" if b["agent_steps"] else ""))
    return 0

def main():
    a = sys.argv[1:]
    cmd = a[0] if a else ""
    if cmd == "check":
        return check()
    if cmd == "init":
        return init()
    if cmd == "set" and len(a) > 1:
        set_values(dict(x.split("=", 1) for x in a[1:] if "=" in x)); print("saved in " + bc.ENV_FILE); return 0
    if cmd == "new-batch" and len(a) >= 2:
        ms = [a[i + 1] for i, x in enumerate(a) if x == "--manifest" and i + 1 < len(a)]
        note = next((a[i + 1] for i, x in enumerate(a) if x == "--note" and i + 1 < len(a)), "")
        return new_batch(a[1], ms, note)
    if cmd == "add" and len(a) >= 3:
        if a[1] not in bc.batch_names():
            print("no such batch: " + a[1]); return 2
        for p in a[2:]:
            bc.append_line(os.path.join(bc.BATCHES, a[1], "MANIFEST"), os.path.abspath(os.path.expanduser(p)))
        print(f"added {len(a) - 2} path(s) to {a[1]}")
        return 0
    if cmd == "list":
        return listing()
    print(__doc__); return 2

if __name__ == "__main__":
    sys.exit(main())
```

`scripts/backup_common.py`:

```python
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
```

`scripts/backup_run.py`:

```python
#!/usr/bin/env python3
"""Run backups.
backup_run.py --due              every batch whose schedule says it is due
backup_run.py --batch <name>     one batch now   (add --preprocessed once the agent did its preprocess.md steps)
backup_run.py --all              every batch now
backup_run.py --start            for a start item: report the last runs' failures (NOTIFY:), name batches that
                                 wait on the agent (CONTEXT:), and start due batches in the background, detached,
                                 so a long backup never holds up the session
--dry-run                        list what would be copied, change nothing
Each batch: read its manifests (append-only lists), copy the files into a staging folder (text files with
secrets taken out unless the batch is unredacted), run its preprocess script if it has one, then copy the
staging folder to a new dated folder at the destination and check every file's checksum (method copy),
or hand the staging folder to the batch's own command (method command). Missing files are a warning.
Exit 0 = ok, 1 = warnings, 2 = a batch failed. Log: Logs/Backups/YYYY-MM/yyyymmdd_backups.log."""
import os, shutil, subprocess, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import backup_common as bc

def lock(name):
    p = os.path.join(bc.STATE, name + ".lock")
    os.makedirs(bc.STATE, exist_ok=True)
    try:
        fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL)
        os.write(fd, str(os.getpid()).encode()); os.close(fd)
        return p
    except FileExistsError:
        try:
            pid = int(open(p).read().strip() or 0)
            os.kill(pid, 0)
            return None                       # another run of this batch is going
        except (ValueError, OSError):
            os.remove(p)                      # left by a run that died
            return lock(name)

def stage(b, staging, dry):
    """Copy the manifest's files into staging, mirroring their absolute paths. Returns counts and problems."""
    copied, redacted, missing, skipped_raw = 0, 0, [], []
    for entry, raw in bc.manifest_entries(b):
        if raw and b["redact"]:
            skipped_raw.append(entry); continue
        files = list(bc.expand(entry))
        if not files:
            missing.append(entry); continue
        for src in files:
            rel = os.path.abspath(src).lstrip(os.sep).replace(":", "")
            dst = os.path.join(staging, rel)
            copied += 1
            if dry:
                continue
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            data = open(src, "rb").read()
            if b["redact"] and not raw and len(data) <= bc.TEXT_LIMIT and b"\0" not in data[:8192]:
                try:
                    text = data.decode("utf-8")
                    new = bc.redact(text)
                    if new != text:
                        redacted += 1
                    data = new.encode("utf-8")
                except UnicodeDecodeError:
                    pass
            with open(dst, "wb") as f:
                f.write(data)
            shutil.copystat(src, dst)
    return copied, redacted, missing, skipped_raw

def run_batch(name, preprocessed=False, dry=False):
    b = bc.batch(name)
    res = {"batch": name, "status": "ok", "notes": [], "dest": ""}
    if b["agent_steps"] and not preprocessed:
        res.update(status="waits", notes=[f"waits on the agent: follow {b['agent_steps']}, then run "
                                          f"backup_run.py --batch {name} --preprocessed"])
        return res
    if b["method"] == "copy" and not b["dest"]:
        res.update(status="error", notes=["no destination: set BACKUP_DEFAULT_DEST or DEST in batch.env"])
        return res
    lk = None if dry else lock(name)
    if not dry and not lk:
        res.update(status="warn", notes=["skipped: this batch is already running"])
        return res
    st = bc.load_state(name)
    st["last_try"] = time.time()
    stamp = f"{bc.now():%Y%m%d-%H%M%S}"
    staging = os.path.join(bc.STATE, "staging", f"{name}-{stamp}")
    try:
        copied, redacted, missing, skipped_raw = stage(b, staging, dry)
        res["notes"].append(f"{copied} file(s)" + (f", secrets taken out of {redacted}" if redacted else "")
                            + (", redacted" if b["redact"] else ", NOT redacted (as asked)"))
        if missing:
            res["status"] = "warn"
            res["notes"].append("missing (skipped): " + "; ".join(missing[:20]) + (f" and {len(missing) - 20} more" if len(missing) > 20 else ""))
        if skipped_raw:
            res["notes"].append("left out because they can't be redacted: " + "; ".join(skipped_raw))
        if dry:
            return res
        if b["preprocess"]:
            script = os.path.join(b["dir"], "scripts", b["preprocess"])
            r = subprocess.run(["bash", script] if script.endswith(".sh") else [sys.executable, "-I", script],
                               env=dict(os.environ, BACKUP_STAGING=staging, BACKUP_BATCH=name),
                               capture_output=True, text=True, timeout=3600)
            if r.returncode != 0:
                raise RuntimeError(f"preprocess {b['preprocess']} exit {r.returncode}: {(r.stderr or r.stdout)[-2000:]}")
        if b["method"] == "copy":
            dest = os.path.join(b["dest"], name, stamp)
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            if os.path.isdir(staging):
                shutil.copytree(staging, dest)
            else:
                os.makedirs(dest)
            if b["verify"]:
                bad = []
                for dirpath, _, fns in os.walk(staging):
                    for fn in fns:
                        s = os.path.join(dirpath, fn)
                        d = os.path.join(dest, os.path.relpath(s, staging))
                        if not os.path.exists(d) or bc.sha256_file(s) != bc.sha256_file(d):
                            bad.append(os.path.relpath(s, staging))
                if bad:
                    raise RuntimeError(f"{len(bad)} file(s) differ after copying: " + "; ".join(bad[:10]))
                res["notes"].append("checksums match")
            res["dest"] = dest
            runs = sorted(d for d in os.listdir(os.path.join(b["dest"], name)) if d[:8].isdigit())
            for old in runs[:-b["keep"]] if b["keep"] > 0 else []:
                shutil.rmtree(os.path.join(b["dest"], name, old), ignore_errors=True)
        elif b["method"] == "command":
            cmd = b["command"] or os.path.join(b["dir"], "scripts", "backup.sh")
            r = subprocess.run(["bash", "-c", cmd] if b["command"] else ["bash", cmd],
                               env=dict(os.environ, BACKUP_STAGING=staging, BACKUP_BATCH=name, BACKUP_DEST=b["dest"],
                                        BACKUP_STAMP=stamp),
                               capture_output=True, text=True, timeout=6 * 3600)
            if r.returncode != 0:
                raise RuntimeError(f"backup command exit {r.returncode}: {(r.stderr or r.stdout)[-2000:]}")
            res["notes"].append("command ok" + (f": {r.stdout.strip()[-300:]}" if r.stdout.strip() else ""))
        else:
            raise RuntimeError(f"unknown method {b['method']!r} (copy or command)")
        st.update(last_ok=time.time(), last_status=res["status"], last_dest=res["dest"], last_error="")
    except Exception as e:
        res["status"] = "error"
        res["notes"].append(f"{type(e).__name__}: {e}")
        st.update(last_status="error", last_error=str(e)[:500], reported=False)
    finally:
        if not dry:
            shutil.rmtree(staging, ignore_errors=True)
            bc.save_state(name, st)
            if lk:
                os.remove(lk)
    return res

def log(results):
    if not results:
        return None
    t = bc.now()
    path = os.path.join(bc.LOG_DIR, f"{t:%Y-%m}", f"{t:%Y%m%d}_backups.log")
    text = "".join(f"\nTime: {t.isoformat(timespec='seconds')}\nBatch: {r['batch']}\nStatus: {r['status']}\n"
                   f"Destination: {r['dest'] or '-'}\nOutput: {' | '.join(r['notes'])}\n" for r in results)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
    try:
        os.write(fd, text.encode("utf-8"))
    finally:
        os.close(fd)
    return path

def start():
    """Start item: report, then start due batches detached, and return at once."""
    for n in bc.batch_names():
        st = bc.load_state(n)
        if st.get("last_status") == "error" and not st.get("reported"):
            print(f"NOTIFY: the {n} backup failed: {st.get('last_error', '')[:300]} (details in Logs/Backups)")
            st["reported"] = True
            bc.save_state(n, st)
    due = [n for n in bc.batch_names() if bc.due(n)]
    waits = [n for n in due if bc.batch(n)["agent_steps"]]
    for n in waits:
        print(f"CONTEXT: scheduled-backups: the {n} backup is due and needs your steps first: follow "
              f"{bc.batch(n)['agent_steps']}, then run backup_run.py --batch {n} --preprocessed")
    go = [n for n in due if n not in waits]
    if go:
        args = [sys.executable, "-I", os.path.abspath(__file__)] + sum((["--batch", n] for n in go), [])
        subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True)
        print(f"backups started in the background: {', '.join(go)}")
    else:
        print("backups: nothing due")
    return 0

def main():
    a = sys.argv[1:]
    if "--start" in a:
        return start()
    dry = "--dry-run" in a
    pre = "--preprocessed" in a
    if "--all" in a:
        names = bc.batch_names()
    elif "--due" in a:
        names = [n for n in bc.batch_names() if bc.due(n)]
    else:
        names = [a[i + 1] for i, x in enumerate(a) if x == "--batch" and i + 1 < len(a)]
        unknown = [n for n in names if n not in bc.batch_names()]
        if unknown or not names:
            print(__doc__ if not names else f"no such batch: {', '.join(unknown)}"); return 2
    results = [run_batch(n, preprocessed=pre, dry=dry) for n in names]
    path = None if dry else log(results)
    for r in results:
        print(f"{r['batch']}: {r['status']}: " + " | ".join(r["notes"]) + (f" -> {r['dest']}" if r["dest"] else ""))
    if path and any(r["status"] != "ok" for r in results):
        print("log: " + path)
    if not names:
        print("backups: nothing due")
    return 2 if any(r["status"] == "error" for r in results) else 1 if any(r["status"] in ("warn", "waits") for r in results) else 0

if __name__ == "__main__":
    sys.exit(main())
```
