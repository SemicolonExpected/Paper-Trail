# tool-log: scripts

The text of every script in `scripts/`, for when that folder is missing. Save each one into `Logs/scripts/` (or `~/.toollog/`) under the name given, exactly as written.

`scripts/toollog_common.py`:

```python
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
```

`scripts/toollog_hook.py`:

```python
#!/usr/bin/env python3
"""ToolLog hook. Register for PreToolUse, PostToolUse and PostToolUseFailure.
Reads one hook event (JSON) on stdin and appends one JSON line. Never blocks the tool."""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from toollog_common import write_entry, as_text, redact, wants_help
if wants_help(sys.argv[1:]):
    print(__doc__); sys.exit(0)

try:
    ev = json.load(sys.stdin)
    name = ev.get("tool_name", "?")
    inp = ev.get("tool_input", {})
    cmd = inp.get("command") if name == "Bash" and isinstance(inp, dict) else None
    # Never log ToolLog's own writes (no recursion).
    if "toollog_" in json.dumps(inp):
        sys.exit(0)
    kind = ev.get("hook_event_name", "")
    event = {"PreToolUse": "started", "PostToolUseFailure": "failed"}.get(kind, "finished")
    entry = {
        "id": ev.get("tool_use_id") or None,
        "event": event,
        "source": "hook",
        "tool": name,
        "command": redact(cmd if cmd is not None else f"{name} {json.dumps(inp, ensure_ascii=False)}"),
    }
    if entry["id"] is None:
        del entry["id"]
    if event != "started":
        entry["output"] = redact(as_text(ev.get("tool_response", ev.get("error"))))
    write_entry(entry, ev.get("session_id"))
except Exception:
    pass
sys.exit(0)
```

`scripts/toollog_append.py`:

```python
#!/usr/bin/env python3
"""Manual logging for agents without hooks. Pipe one JSON object on stdin:
{"command": "...", "output": "...", "event": "finished"|"failed"|"started", "id": "...", "sess_id": "..."}
Fields other than command are optional."""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from toollog_common import write_entry, redact, wants_help
if wants_help(sys.argv[1:]):
    print(__doc__); sys.exit(0)

e = json.load(sys.stdin)
entry = {"event": e.get("event", "finished"), "source": "manual",
         "tool": e.get("tool", ""), "command": redact(e["command"])}
if e.get("id"):
    entry["id"] = e["id"]
if "output" in e:
    entry["output"] = redact(e["output"])
print(write_entry(entry, e.get("sess_id")))
```

`scripts/toollog_receive.py`:

```python
#!/usr/bin/env python3
"""Store log files a thread handed off, in this (parent) agent's Logs/threads/<thread uid>/.
Usage: toollog_receive.py <thread uid> [<file or folder> ...]
With only a uid, it makes the thread's folder (for a thread that will log straight into it) and nothing else.
Takes the thread's .jsonl day files and its outputs/*.txt side files. A folder (the thread's Logs) keeps its layout
under threads/<uid>/, including the thread's own threads/ folder if it has one; a loose file goes to
threads/<uid>/YYYY-MM/ (or YYYY-MM/outputs/), the layout of the thread's own Logs, so side-file paths still work. A file received again replaces the stored one only when it is
the same file grown (logs are append only); anything else is refused and left as it was.
Writes threads/README.md if it isn't there."""
import os, re, shutil, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from toollog_common import LOG_DIR, wants_help

README = """# Thread logs

Each folder here holds the tool-call log files of one thread (an agent that this agent started and that hands
its work back to it). A thread hands its files over each night, or before it ends, whichever comes first.

The folders are named by each thread's uid, not its title, because thread titles read like sentences or
snippets and don't make usable folder names.

A thread keeps its own threads' folders inside its own folder (in its own threads/), so these folders form a
family tree of the agents that use tools.
"""

DAY = re.compile(r"^(\d{4})(\d{2})\d{2}_")

def main():
    if len(sys.argv) < 2 or wants_help(sys.argv[1:]):
        print(__doc__); return 0 if len(sys.argv) > 1 else 2
    uid, sources = sys.argv[1], sys.argv[2:]
    if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.\-]*", uid):
        print(f"ERROR: {uid!r} isn't a usable uid (letters, digits, _ . - only)"); return 2
    threads = os.path.join(LOG_DIR, "threads")
    os.makedirs(threads, exist_ok=True)
    if not os.path.exists(os.path.join(threads, "README.md")):
        with open(os.path.join(threads, "README.md"), "w", encoding="utf-8") as f:
            f.write(README)
    os.makedirs(os.path.join(threads, uid), exist_ok=True)
    files = []                                          # (source path, path under threads/<uid>/ or None)
    for s in sources:
        if os.path.isdir(s):
            for root, _, names in os.walk(s):
                files += [(os.path.join(root, n), os.path.relpath(os.path.join(root, n), s)) for n in sorted(names)]
        else:
            files.append((s, None))
    status = 0
    for src, rel in files:
        name = os.path.basename(src)
        m = DAY.match(name)
        is_output = os.path.basename(os.path.dirname(os.path.abspath(src))) == "outputs" and name.endswith(".txt")
        if not m or not (name.endswith(".jsonl") or is_output):
            continue                                    # not a log file: leave it
        if rel is not None:
            dest = os.path.join(threads, uid, rel)
        else:
            dest = os.path.join(threads, uid, f"{m.group(1)}-{m.group(2)}", *(["outputs"] if is_output else []), name)
        dest_dir = os.path.dirname(dest)
        with open(src, "rb") as f:
            new = f.read()
        if os.path.exists(dest):
            with open(dest, "rb") as f:
                old = f.read()
            if old == new:
                print(f"{dest}: already stored"); continue
            if not new.startswith(old):
                print(f"REFUSED {src}: differs from the stored {dest}, which is not just a shorter copy of it")
                status = 1; continue
        os.makedirs(dest_dir, exist_ok=True)
        shutil.copyfile(src, dest + ".tmp")
        os.replace(dest + ".tmp", dest)
        print(dest)
    return status

if __name__ == "__main__":
    sys.exit(main())
```

`scripts/toollog_cmd.py`:

```python
#!/usr/bin/env python3
"""ToolLog slash commands, run by a UserPromptExpansion hook so the agent never sees them.
Handles /tool-log export [subfolder], /export-tool-log [subfolder], /tool-log tree, /logtree and /tool-log help:
runs the command, then blocks the expansion with the result as the reason, which Claude Code shows to the user.
Any other use of /tool-log is left alone, so the skill loads as usual. Also runnable by hand:
toollog_cmd.py export [subfolder] | tree | help"""
import datetime, json, os, re, sys, zipfile
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from toollog_common import LOG_DIR, EXPORT_DIR, wants_help

SKIP = {"scripts"}                     # not logs: the installed scripts
LOGFILE = re.compile(r"^(\d{8})_.*\.(jsonl|log|txt)$")

HELP = """ToolLog commands
  /tool-log export [subfolder]   zip all logs, or one subfolder of Logs (e.g. 2026-12 or threads/<uid>),
                                 into the folder where you open files
  /export-tool-log [subfolder]   same as /tool-log export
  /tool-log tree                 show the Logs folder as a tree, each folder's log files in one line
  /logtree                       same as /tool-log tree
  /tool-log help                 this list (also --help, -- help, —help, — help, on every command)"""

def export(sub):
    root = os.path.realpath(LOG_DIR)
    src = os.path.realpath(os.path.join(root, sub)) if sub else root
    if src != root and not src.startswith(root + os.sep):
        return f"Can't export {sub!r}: it isn't inside {root}."
    if not os.path.isdir(src):
        return f"Can't export {sub!r}: there's no such folder in {root}."
    out_dir = os.path.realpath(EXPORT_DIR)
    os.makedirs(out_dir, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    label = re.sub(r"[^A-Za-z0-9_.-]+", "-", sub.strip("/")) if sub else "all"
    dest = os.path.join(out_dir, f"tool-log_{label}_{stamp}.zip")
    n = 0
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as z:
        for d, dirs, files in os.walk(src):
            dirs[:] = sorted(x for x in dirs if os.path.relpath(os.path.join(d, x), root) not in SKIP
                             and os.path.realpath(os.path.join(d, x)) != out_dir)
            for f in sorted(files):
                p = os.path.join(d, f)
                if p != dest:                          # an export folder inside Logs: not the zip itself
                    z.write(p, os.path.relpath(p, root)); n += 1
    return f"Exported {n} file{'s' * (n != 1)} from {os.path.relpath(src, os.path.dirname(root))} to {dest}"

def leaf(files):
    days = sorted({m.group(1) for f in files if (m := LOGFILE.match(f))})
    if not days:
        return f"{len(files)} file{'s' * (len(files) != 1)}"
    span = days[0] if len(days) == 1 else f"{days[0]} … {days[-1]}"
    return f"{len(files)} log file{'s' * (len(files) != 1)}, {span}"

def tree():
    root = os.path.realpath(LOG_DIR)
    if not os.path.isdir(root):
        return f"No Logs folder at {root}."
    lines = [os.path.basename(root) + "/"]
    def walk(d, pre):
        names = sorted(os.listdir(d))
        dirs = [x for x in names if os.path.isdir(os.path.join(d, x)) and not (d == root and x in SKIP)]
        files = [x for x in names if os.path.isfile(os.path.join(d, x))]
        items = [("f", x) for x in files if not LOGFILE.match(x)]           # README and the like, by name
        logs = [x for x in files if LOGFILE.match(x)]
        if logs:
            items.append(("l", leaf(logs)))
        items += [("d", x) for x in dirs]
        for i, (kind, name) in enumerate(items):
            last = i == len(items) - 1
            lines.append(pre + ("└── " if last else "├── ") + (name + "/" if kind == "d" else name))
            if kind == "d":
                walk(os.path.join(d, name), pre + ("    " if last else "│   "))
    walk(root, "")
    return "\n".join(lines)

def run(cmd, args):
    if wants_help(args):
        return HELP
    if cmd == "export":
        return export(args[0] if args else "")
    if cmd == "tree":
        return tree()
    return HELP

def main():
    if len(sys.argv) > 1:                                  # by hand
        print(run(sys.argv[1], sys.argv[2:])); return 0
    try:
        ev = json.load(sys.stdin)
    except Exception:
        return 0
    name = str(ev.get("command_name", "")).rsplit(":", 1)[-1]
    args = str(ev.get("command_args", "")).split()
    if name == "export-tool-log":
        cmd = "export"
    elif name == "logtree":
        cmd = "tree"
    elif name == "tool-log" and wants_help(args):
        cmd = "help"
    elif name == "tool-log" and args and args[0] in ("export", "tree"):
        cmd, args = args[0], args[1:]
    else:
        return 0                                           # not ours: let it expand as usual
    print(json.dumps({"decision": "block", "reason": run(cmd, args)}, ensure_ascii=False))
    return 0

if __name__ == "__main__":
    sys.exit(main())
```

`scripts/jsonl2log.py`:

```python
#!/usr/bin/env python3
"""Flatten ToolLog JSONL files into plain-text logs.
Usage: jsonl2log.py <file|folder> [...] [ext=log]
Folders are searched recursively. Each X.jsonl becomes X.<ext> next to it."""
import glob, json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from toollog_common import wants_help
if wants_help(sys.argv[1:]):
    print(__doc__); sys.exit(0)

args = [a for a in sys.argv[1:] if not a.startswith("ext=")]
ext = next((a[4:] for a in sys.argv[1:] if a.startswith("ext=")), "log").lstrip(".")
files = []
for a in args or ["."]:
    files += sorted(glob.glob(os.path.join(a, "**", "*.jsonl"), recursive=True)) if os.path.isdir(a) else [a]

for path in files:
    base = os.path.dirname(os.path.abspath(path))
    out = os.path.splitext(path)[0] + "." + ext
    with open(path, encoding="utf-8") as f, open(out, "w", encoding="utf-8") as o:
        for line in f:
            if not line.strip():
                continue
            r = json.loads(line)
            output = r.get("output")
            if output is None and r.get("output_file"):
                output = f"[in {r['output_file']}]"
            o.write(f"Time: {r.get('ts_local', '')}\n")
            o.write(f"Role: {r.get('role', '')}\n")
            o.write(f"Session: {r.get('sess_id', '')}\n")
            o.write(f"Event: {r.get('event', '')} ({r.get('source', '')})\n")
            o.write(f"Command: {r.get('command', '')}\n")
            if r.get("event") != "started":
                o.write(f"Output: {output if output is not None else ''}\n")
            o.write("\n")
    print(out)
```

`scripts/toollog_redact.py`:

```python
#!/usr/bin/env python3
"""Make redacted copies of ToolLog files for backup. The originals are never changed.
Usage: toollog_redact.py <source Logs folder or file> <destination folder>
Copies every .jsonl (command and output fields redacted) and every outputs/*.txt (redacted),
keeping the folder layout. Redaction here is always on, whatever TOOLLOG_REDACT says."""
import glob, json, os, re, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from toollog_common import SECRET_PATTERNS, wants_help
if wants_help(sys.argv[1:]):
    print(__doc__); sys.exit(0)

def red(t):
    if not isinstance(t, str):
        return t
    for p, r in SECRET_PATTERNS:
        t = re.sub(p, r, t)
    return t

src, dst = sys.argv[1], sys.argv[2]
root = src if os.path.isdir(src) else os.path.dirname(src)
files = sorted(glob.glob(os.path.join(src, "**", "*.jsonl"), recursive=True)
               + glob.glob(os.path.join(src, "**", "outputs", "*.txt"), recursive=True)) if os.path.isdir(src) else [src]
for path in files:
    out = os.path.join(dst, os.path.relpath(path, root))
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(path, encoding="utf-8") as f, open(out, "w", encoding="utf-8") as o:
        if path.endswith(".jsonl"):
            for line in f:
                if not line.strip():
                    continue
                r = json.loads(line)
                for k in ("command", "output"):
                    r[k] = red(r.get(k))
                r["backup_redacted"] = True
                o.write(json.dumps(r, ensure_ascii=False) + "\n")
        else:
            o.write(red(f.read()))
    print(out)
```

`scripts/toollog_db.py`:

```python
#!/usr/bin/env python3
"""ToolLog's query index: the JSONL logs loaded into a SQLite file, for questions grep answers badly.
The JSONL stays the record; toollog.db (beside this skill's scripts folder, or TOOLLOG_DB) can be deleted at any time
and is rebuilt by the next load. Never logged itself: the hook skips any call that runs a toollog_ script.

toollog_db.py load [--quiet]       read only the lines added since the last load (each file's byte offset is kept; a
                                   line already loaded, by its call id and event, is skipped, so the same line found in
                                   two files doesn't double it), and only whole lines
toollog_db.py query "<SELECT ...>" [--json] [--attach NAME=PATH ...]
                                   load, then run one read-only query; prints a header and tab-separated rows.
                                   --attach opens another skill's database read-only under NAME, for joins
toollog_db.py copy-check [<copy>]  test byte-for-byte copying (see Backup)
toollog_db.py snapshot             load, then copy the database into toollog.snapshot.db (see Backup)
toollog_db.py schema               the tables and their columns

Tables: events (one row per log line: id, event, source, ts_utc, ts_local, day, agent, session, role, sess_id, tool,
command, output, output_file, redaction, file), and the view calls (one row per call: its finished or failed line,
with started_utc from its started line when there is one).
Backup: the database is backed up iff this agent can copy a file byte for byte, which `toollog_db.py copy-check` tests
(the agent copies a probe file the way its backups copy files; the script compares checksums). Passed: each load
that adds lines refreshes a snapshot through SQLite's backup function, never a copy of the live file, and the
backup takes that. Failed or not run: the database is left out, the user is told once, and it is rebuilt from
the JSONL logs. Either way a missing database is refilled from the snapshot when there is one, then synced by the next
load. TOOLLOG_BACKUP_DB=yes|no overrides the check; auto (the default) follows it. The result is kept in
AgentSettings/backup-copy-check.json, so a check another skill ran is reused (ignore this step if it's there).
Exit 3 = this Python has no sqlite3: grep the JSONL instead."""
import json, os, shutil, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import toollog_common as tl

DB = os.environ.get("TOOLLOG_DB") or os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "toollog.db")
COLS = ("id", "event", "source", "ts_utc", "ts_local", "day", "agent", "session", "role", "sess_id", "tool", "command",
        "output", "output_file", "redaction", "file")

SNAP = os.path.join(os.path.dirname(DB), "toollog.snapshot.db")

def connect(readonly=False):
    import sqlite3
    if readonly:
        c = sqlite3.connect(f"file:{DB}?mode=ro", uri=True, timeout=30)
    else:
        os.makedirs(os.path.dirname(DB), exist_ok=True)
        if not os.path.exists(DB) and os.path.exists(SNAP):   # refill from the snapshot; the load syncs it
            shutil.copyfile(SNAP, DB + ".tmp"); os.replace(DB + ".tmp", DB)
        c = sqlite3.connect(DB, timeout=30)
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("CREATE TABLE IF NOT EXISTS events(" + ", ".join(f"{k} TEXT" for k in COLS) + ", PRIMARY KEY(id, event))")
        c.execute("CREATE INDEX IF NOT EXISTS events_day ON events(day)")
        c.execute("CREATE INDEX IF NOT EXISTS events_tool ON events(tool)")
        c.execute("CREATE VIEW IF NOT EXISTS calls AS SELECT e.*, s.ts_utc AS started_utc FROM events e "
                  "LEFT JOIN events s ON s.id = e.id AND s.event = 'started' WHERE e.event IN ('finished', 'failed')")
        c.execute("CREATE TABLE IF NOT EXISTS loaded(file TEXT PRIMARY KEY, offset INTEGER, size INTEGER)")
    c.execute("PRAGMA busy_timeout=30000")
    return c

def row(e, path):
    if not e.get("id") or not e.get("event"):
        return None
    t = e.get("ts_local") or ""
    r = {k: e.get(k) for k in COLS}
    r.update(day=t[:10], file=path)
    for k in ("command", "output"):
        if r[k] is not None and not isinstance(r[k], str):
            r[k] = json.dumps(r[k], ensure_ascii=False)
    r["redaction"] = None if e.get("redaction") is None else str(e.get("redaction"))
    return r

def load():
    c = connect()
    seen = {f: o for f, o, _ in c.execute("SELECT file, offset, size FROM loaded")}
    new = 0
    for root, dirs, files in os.walk(tl.LOG_DIR):
        dirs[:] = [d for d in dirs if d != "outputs"]
        for n in sorted(files):
            if not n.endswith(".jsonl"):
                continue
            p = os.path.join(root, n)
            size = os.path.getsize(p)
            off = seen.get(p, 0)
            if size < off:      # replaced or cut: read again (the keys keep rows from doubling)
                off = 0
            if size == off:
                continue
            with open(p, "rb") as f:
                f.seek(off)
                data = f.read()
            end = data.rfind(b"\n") + 1      # only whole lines
            with c:
                for line in data[:end].splitlines():
                    try:
                        r = row(json.loads(line), p)
                    except ValueError:
                        continue
                    if r:
                        new += c.execute(f"INSERT OR IGNORE INTO events({', '.join(COLS)}) VALUES({', '.join('?' * len(COLS))})",
                                         [r[k] for k in COLS]).rowcount
                c.execute("INSERT OR REPLACE INTO loaded VALUES(?,?,?)", (p, off + end, size))
    c.close()
    if backup_db() and (new or not os.path.exists(SNAP)):
        try:
            snapshot()
        except Exception as e:      # the load itself succeeded; say so and keep the old snapshot
            print(f"snapshot not refreshed: {e}", file=sys.stderr)
    return new


CHECKS = (os.path.join(os.environ.get("AGENT_SETTINGS_DIR", "AgentSettings"), "backup-copy-check.json"), os.path.join(os.path.dirname(DB), ".backup-copy-check.json"))       # shared first: a check another skill ran counts

ROUTE = ('If the backup goes to GitHub through a connector that can only write text, and git is installed here, name git to the user as an option, with its tradeoff: git copies binaries properly, but its writes skip the approval prompts the connector asks for. Switch only if the user chooses it, then run copy-check again through git. Until then, rebuilding is the backup.')

def backup_db():
    """True iff the database is backed up as a snapshot: TOOLLOG_BACKUP_DB=yes|no, or auto (the default), which follows
    the copy check (copy_check). Not run yet = no."""
    v = os.environ.get("TOOLLOG_BACKUP_DB", "auto").strip().lower()
    if v in ("yes", "no"):
        return v == "yes"
    for p in CHECKS:
        try:
            with open(p, encoding="utf-8") as f:
                return json.load(f).get("ok") is True
        except (OSError, ValueError, AttributeError):
            continue
    return False

def copy_check(copy=None):
    """Without a path: write a probe file (every byte value, then random bytes) and say how to copy it. With the
    path of the agent's copy: compare checksums, keep the result for every skill, and say what follows."""
    import hashlib
    probe = os.path.join(os.path.dirname(DB), "copy-probe.bin")
    if copy is None:
        os.makedirs(os.path.dirname(probe), exist_ok=True)
        with open(probe, "wb") as f:
            f.write(bytes(range(256)) * 16 + os.urandom(4096))
        print(f"Copy {probe} to a new path the way your backups copy files (a shell cp, a file-copy tool, the backup "
              f"tool itself), without reading it as text and writing it back. Then run: toollog_db.py copy-check <the copy>")
        return 0
    def sha(p):
        with open(p, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()
    try:
        want, got = sha(probe), (sha(copy) if os.path.exists(copy) else "")
    except OSError as e:
        print(f"ERROR: {e} (run toollog_db.py copy-check with no path first)"); return 1
    ok = bool(got) and got == want
    rec = {"ok": ok, "checked_at": __import__("datetime").datetime.now().astimezone().isoformat(timespec="seconds"),
           "probe_sha256": want, "copy_sha256": got, "by": "tool-log"}
    target = CHECKS[0] if os.path.isdir(os.path.dirname(CHECKS[0])) else CHECKS[1]
    os.makedirs(os.path.dirname(target), exist_ok=True)
    with open(target + ".tmp", "w", encoding="utf-8") as f:
        json.dump(rec, f, indent=1)
    os.replace(target + ".tmp", target)
    if ok:
        print(f"PASS: copies are byte for byte. toollog.db is backed up as a snapshot (raw: in the MANIFEST, so only "
              "unredacted backups take it; a database can't be redacted).")
        return 0
    print(f"FAIL: the copy differs from the probe. Tell the user once: \"I can't copy database files byte for byte here, "
          f"so toollog.db stays out of backups. It's rebuilt from the JSONL logs, which are backed up.\" " + ROUTE)
    return 1

def snapshot():
    """Copy the database through SQLite's backup function into one self-contained file, which replaces the old one
    only when whole and checked. A live database copied byte by byte can be caught mid-write; this can't."""
    import sqlite3
    src = connect()
    tmp = SNAP + ".tmp"
    if os.path.exists(tmp):
        os.remove(tmp)
    dst = sqlite3.connect(tmp)
    try:
        src.backup(dst)
        dst.execute("PRAGMA journal_mode=DELETE")      # one file, no -wal beside it
        ok = dst.execute("PRAGMA quick_check").fetchone()[0] == "ok"
    finally:
        dst.close(); src.close()
    if not ok:
        os.remove(tmp)
        raise RuntimeError("the snapshot failed its check; the previous one is kept")
    os.replace(tmp, SNAP)
    return SNAP

def main():
    a = sys.argv[1:]
    if tl.wants_help(a):
        print(__doc__); return 0
    try:
        import sqlite3  # noqa: F401
    except ImportError:
        print("no sqlite3 in this Python: grep the JSONL in " + tl.LOG_DIR); return 3
    if a[:1] == ["load"]:
        n = load()
        if "--quiet" not in a:
            print(f"{n} new lines loaded into {DB}")
        return 0
    if a[:1] == ["copy-check"]:
        return copy_check(a[1] if len(a) > 1 else None)
    if a[:1] == ["snapshot"]:
        load()
        print(snapshot()); return 0
    if a[:1] == ["schema"]:
        print("events(" + ", ".join(COLS) + ")\ncalls = events (finished or failed) + started_utc"); return 0
    if a[:1] == ["query"] and len(a) > 1:
        load()
        c = connect(readonly=True)
        try:
            for i, x in enumerate(a):
                if x == "--attach" and i + 1 < len(a) and "=" in a[i + 1]:
                    name, path = a[i + 1].split("=", 1)
                    c.execute("ATTACH DATABASE ? AS " + "".join(ch for ch in name if ch.isalnum() or ch == "_"),
                              (f"file:{os.path.abspath(path)}?mode=ro",))
            cur = c.execute(a[1])
        except Exception as e:
            print(f"ERROR: {e}"); return 1
        names = [d[0] for d in cur.description or []]
        rows = cur.fetchall()
        if "--json" in a:
            for r in rows:
                print(json.dumps(dict(zip(names, r)), ensure_ascii=False))
        else:
            print("\t".join(names))
            for r in rows:
                print("\t".join("" if v is None else str(v) for v in r))
        return 0
    print(__doc__); return 2

if __name__ == "__main__":
    sys.exit(main())
```
