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
