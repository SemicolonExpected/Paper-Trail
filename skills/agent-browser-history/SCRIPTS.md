# agent-browser-history: scripts

The text of every script in `scripts/`, for when that folder is missing. Save each one into `AgentSettings/agent-browser-history/scripts/` under the name given, exactly as written.

`scripts/abh_common.py`:

```python
"""agent-browser-history: settings and helpers, imported only by this skill's own scripts.

Layout once installed:
  <home>/AgentSettings/agent-browser-history/  .env, MANIFEST, scripts/, .state/ (last page per tab)
  <home>/Logs/BrowserHistory/YYYY-MM/yyyymmdd_<Agent>_<session>_BrowserHistory.jsonl   one line per page
                                     yyyymmdd_<Agent>_<session>_BrowserHistory.txt     readable view (abh_view.py)"""
import datetime, hashlib, json, os, re, urllib.parse
from zoneinfo import ZoneInfo

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL_DIR = os.path.dirname(HERE)                       # AgentSettings/agent-browser-history
SCHEMA = 1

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

ENV_FILE = os.environ.get("BROWSERHISTORY_ENV") or os.path.join(SKILL_DIR, ".env")
CFG = read_env(ENV_FILE)
CFG.update({k: v for k, v in os.environ.items() if k.startswith("BROWSERHISTORY_") or k in ("AGENT_SETTINGS_DIR", "AGENT_HOME")})
def cfg(key, default=""):
    return CFG.get(key, default)

SETTINGS_DIR = os.path.abspath(cfg("AGENT_SETTINGS_DIR", os.path.dirname(SKILL_DIR)))
HOME_DIR = os.path.abspath(cfg("AGENT_HOME", os.path.dirname(SETTINGS_DIR)))
LOG_DIR = os.path.abspath(cfg("BROWSERHISTORY_DIR", os.path.join(HOME_DIR, "Logs", "BrowserHistory")))
STATE = os.path.abspath(cfg("BROWSERHISTORY_STATE", os.path.join(SKILL_DIR, ".state")))
MANIFEST = os.path.join(SKILL_DIR, "MANIFEST")
REDACT = cfg("BROWSERHISTORY_REDACT", "1") == "1"      # 1 = drop ?query and #fragment (sign-in tokens live there)
AGENT = cfg("BROWSERHISTORY_AGENT", "ClaudeCode")
SESSION = cfg("BROWSERHISTORY_SESSION", "session")
ROLE = cfg("BROWSERHISTORY_ROLE", "main")
TZ = cfg("BROWSERHISTORY_TZ", "")
EXT = cfg("BROWSERHISTORY_VIEW_EXT", "txt")             # extension of the readable view (txt opens on phones)

SECRET_PATTERNS = [  # same list as ToolLog's, copied so the skills stay independent
    (r"sk-[A-Za-z0-9_\-]{16,}", "[redacted]"),
    (r"gh[pousr]_[A-Za-z0-9]{20,}", "[redacted]"),
    (r"github_pat_[A-Za-z0-9_]{20,}", "[redacted]"),
    (r"xox[abposr]-[A-Za-z0-9\-]{10,}", "[redacted]"),
    (r"AKIA[0-9A-Z]{16}", "[redacted]"),
    (r"AIza[0-9A-Za-z_\-]{35}", "[redacted]"),
    (r"(?i)(bearer )[A-Za-z0-9._\-]{20,}", r"\1[redacted]"),
    (r"(?i)((?:password|passwd|secret|token|api_key|apikey)[\"']?\s*[:=]\s*[\"']?)[^\s\"',;]{6,}", r"\1[redacted]"),
]

def now():
    return datetime.datetime.now(ZoneInfo(TZ)) if TZ else datetime.datetime.now().astimezone()

def slug(s):
    return re.sub(r"[^\w.\-]+", "-", str(s).strip()).strip("-").lower() or "x"

def clean_url(url):
    """With redaction on: no user:password@, no ?query, no #fragment, secrets in the path taken out."""
    url = (url or "").strip()
    if not REDACT or not url:
        return url
    try:
        p = urllib.parse.urlsplit(url)
    except ValueError:
        return "[unreadable address]"
    host = p.hostname or ""
    if p.port:
        host += f":{p.port}"
    out = urllib.parse.urlunsplit((p.scheme, host, p.path, "", ""))
    for pat, rep in SECRET_PATTERNS:
        out = re.sub(pat, rep, out)
    return out

def clean_title(title):
    title = (title or "").strip()
    if REDACT:
        for pat, rep in SECRET_PATTERNS:
            title = re.sub(pat, rep, title)
    return title

def response_text(v):
    """A tool's response as text: a string, a list of content blocks, or a dict holding either."""
    if v is None:
        return ""
    if isinstance(v, str):
        return v
    if isinstance(v, list):
        return "\n".join(response_text(x) for x in v)
    if isinstance(v, dict):
        if "text" in v and isinstance(v["text"], str):
            return v["text"]
        for k in ("content", "result", "output", "stdout"):
            if k in v:
                return response_text(v[k])
        return json.dumps(v, ensure_ascii=False)
    return str(v)

URL_RES = [re.compile(r"(?im)^\W*page url:\s*(\S+)"),                    # "- Page URL: https://..." (Playwright-style)
           re.compile(r"(?im)^\s*[-*]?\s*(?:current |tab )?url:\s*(\S+)"),  # "URL: ..." (not a snapshot's "- /url:" link)
           re.compile(r"(?i)\"(?:url|currentUrl|tab_url)\"\s*:\s*\"([^\"]+)\"")]   # JSON
TITLE_RES = [re.compile(r"(?im)^\W*page title:\s*(.*)$"),
             re.compile(r"(?im)^\s*[-*]?\s*(?:current |tab )?title:\s*(.*)$"),
             re.compile(r"(?i)\"(?:title|tab_title)\"\s*:\s*\"([^\"]*)\"")]

def parse_page(text):
    """(url, title) the tool's output says the page is on, or (None, None)."""
    url = title = None
    for r in URL_RES:
        m = r.search(text or "")
        if m:
            url = m.group(1).strip().rstrip(",")
            break
    for r in TITLE_RES:
        m = r.search(text or "")
        if m:
            title = m.group(1).strip()
            break
    return url, title

def via_for(tool, tool_input):
    """How the agent got to the page, from the tool's name."""
    t = (tool or "").lower().rsplit("__", 1)[-1]
    ti = tool_input or {}
    if "back" in t:
        return "back"
    if "forward" in t:
        return "forward"
    if "navigate" in t or t in ("goto", "open_url", "open"):
        return "typed"
    if "tab" in t and str(ti.get("action", "new")).lower() in ("new", "create", "open"):
        return "new tab"
    if "click" in t or "drag" in t:
        return "click"
    if t in ("browser_type", "type", "fill", "browser_fill_form", "form_input") or "select" in t or "fill" in t:
        return "form"
    if "key" in t or "press" in t:
        return "key"
    if any(w in t for w in ("snapshot", "screenshot", "wait", "hover", "read", "get_page", "find")):
        return "page"          # the tool only looked: the page moved by itself (a late redirect or a script)
    return "other"

def tab_key(tool_input, session_id):
    ti = tool_input or {}
    tab = ti.get("window") or ti.get("tabId") or ti.get("tab_id") or ti.get("tab") or ti.get("index") or "main"
    return f"{slug(session_id or 'session')}~{slug(tab)}", str(tab)

def _state_path(key):
    return os.path.join(STATE, "tabs", key + ".json")

def load_tab(key):
    try:
        with open(_state_path(key), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}

def save_tab(key, st):
    p = _state_path(key)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = f"{p}.tmp{os.getpid()}"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(st, f)
    os.replace(tmp, p)

def last_page_anywhere(session_key):
    """The newest page in any tab of this session: the opener of a new tab."""
    best = {}
    d = os.path.join(STATE, "tabs")
    if os.path.isdir(d):
        for n in os.listdir(d):
            if n.startswith(session_key + "~") and n.endswith(".json"):
                st = load_tab(n[:-5])
                if st.get("ts", 0) > best.get("ts", 0):
                    best = st
    return best

FOLLOWED = ("click", "form", "key", "new tab", "page", "other")   # vias that count as reached from the page before

def same_page(a, b):
    """Two addresses that differ only by a trailing slash or the host's case."""
    def norm(u):
        try:
            p = urllib.parse.urlsplit(u or "")
        except ValueError:
            return u
        return (p.scheme.lower(), (p.netloc or "").lower(), p.path.rstrip("/") or "/", p.query)
    return norm(a) == norm(b)

def day_file(t):
    month = os.path.join(LOG_DIR, f"{t:%Y-%m}")
    return month, os.path.join(month, f"{t:%Y%m%d}_{AGENT}_{slug(SESSION)}_BrowserHistory.jsonl")

def record(raw_url, title, via, tool="", tool_input=None, session_id="", requested=None):
    """Log one page if it differs from the tab's last page. Returns the entry, or None when nothing changed."""
    if not raw_url or raw_url.startswith(("about:blank", "chrome://newtab")):
        return None
    key, tab = tab_key(tool_input, session_id)
    st = load_tab(key)
    url = clean_url(raw_url)
    if st.get("raw") == raw_url and via not in ("typed", "redirect", "back", "forward"):   # same page: nothing to log
        if title and title != st.get("title"):
            st["title"] = title; save_tab(key, st)
        return None
    opener = st
    if via == "new tab" or (not st and via in FOLLOWED):
        opener = last_page_anywhere(key.split("~", 1)[0])
    t = now()
    e = {"v": SCHEMA,
         "ts_utc": t.astimezone(datetime.timezone.utc).isoformat(timespec="milliseconds"),
         "ts_local": t.isoformat(sep=" ", timespec="seconds"),
         "url": url, "title": clean_title(title), "via": via,
         "from": opener.get("url", ""), "from_id": opener.get("id", "") if via in FOLLOWED else "",
         "tool": tool, "tab": tab, "session": SESSION, "session_id": session_id or "", "agent": AGENT, "role": ROLE,
         "redaction": REDACT}
    if requested and via == "redirect":
        e["requested"] = clean_url(requested)            # where it was sent; it landed somewhere else (a redirect)
    e["id"] = hashlib.sha1(json.dumps(e, sort_keys=True).encode()).hexdigest()[:12]
    month, path = day_file(t)
    os.makedirs(month, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
    try:
        os.write(fd, (json.dumps(e, ensure_ascii=False) + "\n").encode("utf-8"))   # one write: lines never interleave
    finally:
        os.close(fd)
    save_tab(key, {"raw": raw_url, "url": url, "title": e["title"], "id": e["id"], "ts": t.timestamp()})
    return e

def log_error(msg):
    try:
        os.makedirs(STATE, exist_ok=True)
        with open(os.path.join(STATE, "errors.log"), "a", encoding="utf-8") as f:
            f.write(f"{now().isoformat(timespec='seconds')} {msg}\n")
    except OSError:
        pass

def append_line(path, text):
    """Add one line to an append-only file in a single write."""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
    try:
        os.write(fd, (text.rstrip("\n") + "\n").encode("utf-8"))
    finally:
        os.close(fd)
```

`scripts/abh_db.py`:

```python
#!/usr/bin/env python3
"""agent-browser-history's query index: the JSONL history loaded into a SQLite file, for questions grep answers badly.
The JSONL stays the record; history.db can be deleted at any time and is rebuilt by the next load.

abh_db.py load [--quiet]          read only the lines added since the last load (each file's byte offset is kept;
                                   a line already loaded, by its id, is skipped), and only whole lines
abh_db.py query "<SELECT ...>" [--json] [--attach NAME=PATH ...]
                                   load, then run one read-only query; prints a header and tab-separated rows.
                                   --attach opens another skill's database read-only under NAME, for joins
                                   (for example tool-log's calls: --attach t=<path>/toollog.db, then t.calls)
abh_db.py copy-check [<copy>]      test byte-for-byte copying (see Backup)
abh_db.py snapshot                 load, then copy the database into history.snapshot.db (see Backup)
abh_db.py schema                   the table and its columns

Table pages: id (primary key), ts_utc, ts_local, day (YYYY-MM-DD, local), url, host, title, via, from_url, from_id,
tool, tab, session, session_id, agent, role, requested, file.
Backup: the database is backed up iff this agent can copy a file byte for byte, which `abh_db.py copy-check` tests
(the agent copies a probe file the way its backups copy files; the script compares checksums). Passed: each load
that adds lines refreshes a snapshot through SQLite's backup function, never a copy of the live file, and the
backup takes that. Failed or not run: the database is left out, the user is told once, and it is rebuilt from
the JSONL history. Either way a missing database is refilled from the snapshot when there is one, then synced by the next
load. BROWSERHISTORY_BACKUP_DB=yes|no overrides the check; auto (the default) follows it. The result is kept in
AgentSettings/backup-copy-check.json, so a check another skill ran is reused (ignore this step if it's there).
Exit 3 = this Python has no sqlite3: grep the JSONL instead."""
import json, os, shutil, sys, urllib.parse
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import abh_common as abh

DB = os.path.join(abh.SKILL_DIR, "history.db")
COLS = ("id", "ts_utc", "ts_local", "day", "url", "host", "title", "via", "from_url", "from_id", "tool", "tab",
        "session", "session_id", "agent", "role", "requested", "file")

SNAP = os.path.join(abh.SKILL_DIR, "history.snapshot.db")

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
        c.execute("CREATE TABLE IF NOT EXISTS pages(" + ", ".join(
            f"{k} TEXT PRIMARY KEY" if k == "id" else f"{k} TEXT" for k in COLS) + ")")
        c.execute("CREATE INDEX IF NOT EXISTS pages_day ON pages(day)")
        c.execute("CREATE INDEX IF NOT EXISTS pages_host ON pages(host)")
        c.execute("CREATE TABLE IF NOT EXISTS loaded(file TEXT PRIMARY KEY, offset INTEGER, size INTEGER)")
    c.execute("PRAGMA busy_timeout=30000")
    return c

def row(e, path):
    if "id" not in e:
        return None
    t = e.get("ts_local", "")
    return {"id": e["id"], "ts_utc": e.get("ts_utc"), "ts_local": t, "day": t[:10], "url": e.get("url"),
            "host": urllib.parse.urlsplit(e.get("url") or "").hostname or "", "title": e.get("title"),
            "via": e.get("via"), "from_url": e.get("from"), "from_id": e.get("from_id"), "tool": e.get("tool"),
            "tab": e.get("tab"), "session": e.get("session"), "session_id": e.get("session_id"),
            "agent": e.get("agent"), "role": e.get("role"), "requested": e.get("requested"), "file": path}

def load():
    """Returns the number of new rows."""
    c = connect()
    seen = {f: (o, s) for f, o, s in c.execute("SELECT file, offset, size FROM loaded")}
    new = 0
    for root, _, files in os.walk(abh.LOG_DIR):
        for n in sorted(files):
            if not n.endswith(".jsonl"):
                continue
            p = os.path.join(root, n)
            size = os.path.getsize(p)
            off, _ = seen.get(p, (0, 0))
            if size < off:          # the file was replaced or cut: read it again (ids keep this from doubling rows)
                off = 0
            if size == off:
                continue
            with open(p, "rb") as f:
                f.seek(off)
                data = f.read()
            end = data.rfind(b"\n") + 1      # only whole lines: one being written now waits for the next load
            with c:
                for line in data[:end].splitlines():
                    try:
                        r = row(json.loads(line), p)
                    except ValueError:
                        continue
                    if r:
                        cur = c.execute(f"INSERT OR IGNORE INTO pages({', '.join(COLS)}) VALUES({', '.join('?' * len(COLS))})",
                                        [r[k] for k in COLS])
                        new += cur.rowcount
                c.execute("INSERT OR REPLACE INTO loaded VALUES(?,?,?)", (p, off + end, size))
    c.close()
    if backup_db() and (new or not os.path.exists(SNAP)):
        try:
            snapshot()
        except Exception as e:      # the load itself succeeded; say so and keep the old snapshot
            print(f"snapshot not refreshed: {e}", file=sys.stderr)
    return new


CHECKS = (os.path.join(abh.SETTINGS_DIR, "backup-copy-check.json"), os.path.join(abh.STATE, "backup-copy-check.json"))       # shared first: a check another skill ran counts

ROUTE = ('If the backup goes to GitHub through a connector that can only write text, and git is installed here, name git to the user as an option, with its tradeoff: git copies binaries properly, but its writes skip the approval prompts the connector asks for. Switch only if the user chooses it, then run copy-check again through git. Until then, rebuilding is the backup.')

def backup_db():
    """True iff the database is backed up as a snapshot: BROWSERHISTORY_BACKUP_DB=yes|no, or auto (the default), which follows
    the copy check (copy_check). Not run yet = no."""
    v = abh.cfg("BROWSERHISTORY_BACKUP_DB", "auto").strip().lower()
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
    probe = os.path.join(abh.STATE, "copy-probe.bin")
    if copy is None:
        os.makedirs(os.path.dirname(probe), exist_ok=True)
        with open(probe, "wb") as f:
            f.write(bytes(range(256)) * 16 + os.urandom(4096))
        print(f"Copy {probe} to a new path the way your backups copy files (a shell cp, a file-copy tool, the backup "
              f"tool itself), without reading it as text and writing it back. Then run: abh_db.py copy-check <the copy>")
        return 0
    def sha(p):
        with open(p, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()
    try:
        want, got = sha(probe), (sha(copy) if os.path.exists(copy) else "")
    except OSError as e:
        print(f"ERROR: {e} (run abh_db.py copy-check with no path first)"); return 1
    ok = bool(got) and got == want
    rec = {"ok": ok, "checked_at": __import__("datetime").datetime.now().astimezone().isoformat(timespec="seconds"),
           "probe_sha256": want, "copy_sha256": got, "by": "agent-browser-history"}
    target = CHECKS[0] if os.path.isdir(os.path.dirname(CHECKS[0])) else CHECKS[1]
    os.makedirs(os.path.dirname(target), exist_ok=True)
    with open(target + ".tmp", "w", encoding="utf-8") as f:
        json.dump(rec, f, indent=1)
    os.replace(target + ".tmp", target)
    if ok:
        print(f"PASS: copies are byte for byte. history.db is backed up as a snapshot (raw: in the MANIFEST, so only "
              "unredacted backups take it; a database can't be redacted).")
        return 0
    print(f"FAIL: the copy differs from the probe. Tell the user once: \"I can't copy database files byte for byte here, "
          f"so history.db stays out of backups. It's rebuilt from the JSONL history, which is backed up.\" " + ROUTE)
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
    try:
        import sqlite3  # noqa: F401
    except ImportError:
        print("no sqlite3 in this Python: grep the JSONL in " + abh.LOG_DIR); return 3
    if a[:1] == ["load"]:
        n = load()
        if "--quiet" not in a:
            print(f"{n} new pages loaded into {DB}")
        return 0
    if a[:1] == ["copy-check"]:
        return copy_check(a[1] if len(a) > 1 else None)
    if a[:1] == ["snapshot"]:
        load()
        print(snapshot()); return 0
    if a[:1] == ["schema"]:
        print("pages(" + ", ".join(COLS) + ")"); return 0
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
        except Exception as e:      # a write, or a mistake in the query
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

`scripts/abh_hook.py`:

```python
#!/usr/bin/env python3
"""agent-browser-history hook (after each browser tool call). Reads one hook payload on stdin, turns it into a
neutral event (harness.py, using the agent-harness.json the agent wrote at install), finds the page address and
title in the tool's output, and logs the page when the tab is on a new one.
It prints nothing and always exits 0, so it never gets in a tool call's way."""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import abh_common as abh
import harness

def handle(n):
    if n.get("event") != "after_tool" or n.get("kind") != "browser":
        return None
    tool = n.get("tool", "")
    ti = n.get("input") if isinstance(n.get("input"), dict) else {}
    url, title = abh.parse_page(n.get("output", ""))
    via = n.get("via") or abh.via_for(tool, ti)
    requested = (n.get("url") or ti.get("url")) if via == "typed" else None
    if not url:
        if via != "typed" or not requested:
            return None           # no address in the output and none asked for: nothing to log
        url = requested           # the tool said nothing about where it landed: log where it was sent
    if requested and not abh.same_page(requested, url):
        via = "redirect"          # sent to one address, landed on another
    return abh.record(url, title, via, tool=tool, tool_input=ti, session_id=n.get("session", ""), requested=requested)

def main():
    try:
        text = sys.stdin.read()
        if os.environ.get("BROWSERHISTORY_OFF") == "1" or abh.cfg("BROWSERHISTORY_OFF", "0") == "1":
            return 0
        h = harness.load(abh.SETTINGS_DIR)
        raw = harness.read_payload(text, h) if text.strip() else {}
        n = harness.to_neutral(raw, h, abh.SETTINGS_DIR)
        if n:
            handle(n)
        else:
            harness.note_unmapped(abh.STATE, raw, h)
    except Exception as e:  # a broken log must never break the browser
        abh.log_error(f"hook: {type(e).__name__}: {e}")
    return 0

if __name__ == "__main__":
    sys.exit(main())
```

`scripts/abh_install.py`:

```python
#!/usr/bin/env python3
"""agent-browser-history install helper. Every check is scripted, so the agent only spends words when
something needs the user's answer.
abh_install.py check        prints only what isn't ready: MISSING: (dependencies), ASK: (a question for the user,
                            with its setting), INHERIT: (a setting taken from another skill; mention it), TODO: (a step
                            the agent takes, some with the user's yes). Prints nothing when ready.
                            Exit 0 = ready, 10 = something to ask or do, 11 = a required dependency is missing.
abh_install.py init         create the folders and files, fill .env with defaults for unset settings,
                            add the index line, the start item and the backup batch (each once)
abh_install.py set KEY=VALUE [...]   change settings in .env (keeps comments and other lines)
abh_install.py hook-json    the Claude Code hooks block to add to settings.json (only with the user's yes)"""
import json, os, re, subprocess, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import abh_common as abh
import harness                    # neutral hook events (same file in every skill)

SKILL = "agent-browser-history"
ITEM = "30-agent-browser-history.sh"
MATCHER = "mcp__.*browser.*|mcp__claude-in-chrome__.*|mcp__playwright__.*"   # a guess at the usual tool names
DEFAULTS = [  # key, default, comment; written to .env at init for keys that aren't set yet
    ("BROWSERHISTORY_REDACT", "1", "1 = drop ?query and #fragment from addresses and secrets from titles (default); 0 = keep addresses whole"),
    ("BROWSERHISTORY_AGENT", "ClaudeCode", "agent product name, no spaces or dashes"),
    ("BROWSERHISTORY_SESSION", "session", "session name used in file names (the agent sets it per session where it can)"),
    ("BROWSERHISTORY_TZ", "", "IANA time zone for times; empty = the machine's"),
    ("BROWSERHISTORY_VIEW_EXT", "txt", "extension of the readable view (txt opens as text on phones)"),
    ("BROWSERHISTORY_OFF", "0", "1 = stop logging without removing the hook"),
    ("BROWSERHISTORY_BACKUP_DB", "auto", "yes = back up history.db as a snapshot; no = leave it out (it rebuilds from the "
     "JSONL); auto = follow abh_db.py copy-check"),
]
ASKED = {
    "BROWSERHISTORY_REDACT": "Should page addresses in your browser history drop the part after ? or # (where sign-in "
                             "tokens and search terms live)? yes = 1 (recommended), no = 0",
}

def env_values():
    return abh.read_env(abh.ENV_FILE)

def set_values(pairs):
    lines = open(abh.ENV_FILE, encoding="utf-8").read().splitlines() if os.path.exists(abh.ENV_FILE) else []
    for k, v in pairs.items():
        hit = False
        for i, l in enumerate(lines):
            if re.match(rf"^\s*{re.escape(k)}\s*=", l):
                lines[i], hit = f"{k}={v}", True
        if not hit:
            lines.append(f"{k}={v}")
    os.makedirs(os.path.dirname(abh.ENV_FILE), exist_ok=True)
    tmp = abh.ENV_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    os.replace(tmp, abh.ENV_FILE)

def other_redact():
    """Tool-log's redaction choice, if the user already made one."""
    if "TOOLLOG_REDACT" in os.environ:
        return os.environ["TOOLLOG_REDACT"]
    v = abh.read_env(os.path.join(abh.SETTINGS_DIR, "tool-log", ".env")).get("TOOLLOG_REDACT")
    return v

def hooks_installed():
    proj = os.environ.get("CLAUDE_PROJECT_DIR", os.getcwd())
    for sf in (os.path.expanduser("~/.claude/settings.json"), os.path.join(proj, ".claude", "settings.json"),
               os.path.join(proj, ".claude", "settings.local.json")):
        try:
            if "abh_hook.py" in open(sf, encoding="utf-8").read():
                return True
        except OSError:
            pass
    return False

def startup_tool():
    p = os.path.join(abh.SETTINGS_DIR, "session-startup", "scripts", "startup_install.py")
    return p if os.path.exists(p) else None

def start_item_registered():
    d = os.path.join(abh.SETTINGS_DIR, "session-startup", "startup.d")
    return os.path.isdir(d) and any(n.endswith("-" + SKILL + ".sh") for n in os.listdir(d))

def backup_tool():
    p = os.path.join(abh.SETTINGS_DIR, "scheduled-backups", "scripts", "backup_admin.py")
    return p if os.path.exists(p) else None

def harness_lines(settings_dir):
    """The harness description's install lines, and whether this harness has hooks at all."""
    lines = harness.status(settings_dir)
    return lines, bool(harness.caps(harness.load(settings_dir)).get("hooks", True))

def snapshot_line():
    import abh_db
    return "raw: " + abh_db.SNAP

def backup_lines():
    """Whether this agent can copy a database file byte for byte is tested once per machine (copy-check), and every
    skill reuses the result; this skill's own setting can override it."""
    import abh_db
    out = []
    v = abh.cfg("BROWSERHISTORY_BACKUP_DB", "auto").strip().lower()
    if v not in ("yes", "no") and not any(os.path.exists(p) for p in abh_db.CHECKS):
        out.append("TODO: run abh_db.py copy-check and follow what it prints: it tests whether you can copy a database "
                   "file byte for byte, which decides whether history.db is backed up (skip if another skill's check is there)")
    if abh_db.backup_db() and os.path.exists(abh.MANIFEST) and snapshot_line() not in open(abh.MANIFEST, encoding="utf-8").read().splitlines():
        out.append("TODO: run abh_install.py init (history.db's snapshot isn't in the MANIFEST yet)")
    return out

def other_harness(settings_dir, command, events):
    """For a harness other than Claude Code: what to register, in neutral terms. Returns True when it printed."""
    h = harness.load(settings_dir) or {}
    name = h.get("harness", "")
    if not name or name == "claude-code":
        return False
    print(f"Register this command with {name}'s hooks (only with the user's yes):\n  {command}\nfor these events, "
          "as agent-harness.json maps them:\n" + "\n".join("  - " + e for e in events))
    return True

def check():
    out, code = [], 0
    if sys.version_info < (3, 9):
        out.append("MISSING: Python 3.9 or newer (required; this is " + sys.version.split()[0] + ")"); code = 11
    vals = env_values()
    for key, q in ASKED.items():
        if key in vals or key in os.environ:
            continue
        if other_redact() in ("0", "1"):
            out.append(f"INHERIT: {key}={other_redact()} (same as your tool-log setting)")
            continue
        out.append(f"ASK: {key}: {q}"); code = code or 10
    if not os.path.exists(abh.ENV_FILE) or not os.path.exists(abh.MANIFEST):
        out.append("TODO: run abh_install.py init"); code = code or 10
    hl, has_hooks = harness_lines(abh.SETTINGS_DIR)
    for l in hl:
        out.append(l); code = code or 10
    for l in backup_lines():
        out.append(l); code = code or 10
    if has_hooks and not hooks_installed():
        out.append("TODO: hook not in settings.json: show the user abh_install.py hook-json and add it only with their "
                   "yes (agents without hooks run abh_log.py after each page change instead)"); code = code or 10
    if startup_tool() and not start_item_registered():
        out.append("TODO: start item not registered with session-startup (init does it)"); code = code or 10
    for line in out:
        print(line)
    return code

def index_line(text):
    idx = os.path.join(abh.SETTINGS_DIR, "INDEX.md")
    try:
        fd = os.open(idx, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
        os.write(fd, b"# Agent settings index\n\nOne line per skill, added when it is installed (append-only, newest last).\n"
                     b"Each line: date, skill, what it does, where its settings and data are, its start item and\n"
                     b"backup batch, and how to turn it off.\n\n")
        os.close(fd)
    except FileExistsError:
        pass
    abh.append_line(idx, text)

def init():
    for d in (abh.SKILL_DIR, abh.STATE, abh.LOG_DIR):
        os.makedirs(d, exist_ok=True)
    vals = env_values()
    inherit = other_redact()
    missing = [(k, v, c) for k, v, c in DEFAULTS if k not in vals
               and (k not in ASKED or inherit in ("0", "1"))]          # an unanswered question stays for check
    if missing:
        with open(abh.ENV_FILE, "a", encoding="utf-8") as f:
            if not vals:
                f.write("# agent-browser-history settings. Environment variables with the same names override these.\n")
            for k, v, c in missing:
                if k in ASKED:
                    v = inherit
                f.write(f"# {c}\n{k}={v}\n")
    done = []
    if not os.path.exists(abh.MANIFEST):
        abh.append_line(abh.MANIFEST, "# agent-browser-history MANIFEST: folders to back up, one per line (append-only; duplicates are fine)")
        abh.append_line(abh.MANIFEST, abh.LOG_DIR)
        done.append("MANIFEST started")
    import abh_db
    if abh_db.backup_db() and snapshot_line() not in open(abh.MANIFEST, encoding="utf-8").read().splitlines():
        abh.append_line(abh.MANIFEST, snapshot_line())      # raw: a database can't be redacted, so only unredacted backups take it
        done.append("history.db snapshot added to the MANIFEST")
    marker = os.path.join(abh.SKILL_DIR, ".installed")
    if not os.path.exists(marker):
        item = f"session-startup/startup.d/{ITEM}" if startup_tool() else "none"
        batch = f"scheduled-backups/batches/{SKILL}" if backup_tool() else "none yet"
        index_line(f"- {abh.now():%Y-%m-%d} · agent-browser-history · logs each page the agent's browser lands on, with "
                   f"the page it came from, and writes daily readable views · settings {abh.SKILL_DIR} (.env, MANIFEST) · "
                   f"data {abh.LOG_DIR} · start item {item} · backup batch {batch} · "
                   "off: remove abh_hook.py from settings.json, or BROWSERHISTORY_OFF=1")
        open(marker, "w").write(abh.now().isoformat(timespec="seconds") + "\n")
        done.append("index line added")
    st = startup_tool()
    if st and not start_item_registered():
        where = subprocess.run([sys.executable, "-I", st, "route", SKILL], capture_output=True, text=True).stdout.strip()
        if where in ("session-startup", ""):
            tmp = os.path.join(abh.STATE, ITEM)
            src = open(os.path.join(abh.HERE, "abh_startup_item.sh"), encoding="utf-8").read()
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(src.replace("__ABH_SCRIPTS__", abh.HERE))
            r = subprocess.run([sys.executable, "-I", st, "register", tmp, ITEM], capture_output=True, text=True)
            os.remove(tmp)
            done.append(r.stdout.strip() or r.stderr.strip())
        else:
            print(f"ASK: START_ITEM: session-startup's routing says ask (or names {where}): where should "
                  "agent-browser-history's daily view run?")
    bt = backup_tool()
    if bt and not os.path.isdir(os.path.join(abh.SETTINGS_DIR, "scheduled-backups", "batches", SKILL)):
        r = subprocess.run([sys.executable, "-I", bt, "new-batch", SKILL, "--manifest", abh.MANIFEST,
                            "--note", "the agent's browser history"], capture_output=True, text=True)
        done.append(r.stdout.strip() or r.stderr.strip())
    for d in done:
        print(d)
    return 0

def hook_json():
    h = f"python3 -I {os.path.join(abh.HERE, 'abh_hook.py')}"
    if other_harness(abh.SETTINGS_DIR, h, ["after_tool: browser tools"]):
        return 0
    blk = {"PostToolUse": [{"matcher": MATCHER, "hooks": [{"type": "command", "command": h, "timeout": 10}]}]}
    print(json.dumps({"hooks": blk}, indent=2))
    return 0

def main():
    a = sys.argv[1:]
    if a[:1] == ["check"]:
        return check()
    if a[:1] == ["init"]:
        return init()
    if a[:1] == ["set"] and len(a) > 1:
        set_values(dict(x.split("=", 1) for x in a[1:] if "=" in x)); print("saved in " + abh.ENV_FILE); return 0
    if a[:1] == ["hook-json"]:
        return hook_json()
    print(__doc__); return 2

if __name__ == "__main__":
    sys.exit(main())
```

`scripts/abh_log.py`:

```python
#!/usr/bin/env python3
"""agent-browser-history by hand, for agents without hooks (or to log a page the hook missed).
  abh_log.py --url URL [--title T] [--via typed|click|form|key|back|forward|new tab|redirect|page|other]
             [--tab ID] [--requested URL]
  abh_log.py --tool TOOL_NAME [--tab ID] < tool_output.txt    finds the address and title in a browser tool's output
Prints the logged line, or "unchanged" when the tab was already on that page."""
import argparse, json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import abh_common as abh

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url"); ap.add_argument("--title"); ap.add_argument("--via")
    ap.add_argument("--tab"); ap.add_argument("--tool", default=""); ap.add_argument("--requested")
    ap.add_argument("--session-id", default=os.environ.get("BROWSERHISTORY_SESSION_ID", ""))
    a = ap.parse_args()
    url, title = a.url, a.title
    if not url and not sys.stdin.isatty():
        u, t = abh.parse_page(sys.stdin.read())
        url, title = u, title or t
    url = url or a.requested
    if not url:
        print("no address given or found", file=sys.stderr); return 2
    ti = {"window": a.tab} if a.tab else {}
    via = a.via or (abh.via_for(a.tool, ti) if a.tool else "typed")
    if a.requested and not abh.same_page(a.requested, url):
        via = "redirect"
    e = abh.record(url, title, via, tool=a.tool or "manual", tool_input=ti, session_id=a.session_id,
                   requested=a.requested)
    print(json.dumps(e, ensure_ascii=False) if e else "unchanged")
    return 0

if __name__ == "__main__":
    sys.exit(main())
```

`scripts/abh_startup_item.sh`:

```bash
#!/bin/bash
# timeout: 60
# once: day
# agent-browser-history's item for session-startup's startup.d: brings the query index up to date (new lines
# only; skipped where Python has no sqlite3), then writes the readable view of each finished day.
# At install, __ABH_SCRIPTS__ is replaced with the absolute path of AgentSettings/agent-browser-history/scripts.
python3 -I "__ABH_SCRIPTS__/abh_db.py" load --quiet || true
exec python3 -I "__ABH_SCRIPTS__/abh_view.py" --finished
```

`scripts/abh_view.py`:

```python
#!/usr/bin/env python3
"""agent-browser-history readable views. Turns the JSONL history into a plain text file beside it:
  Pages in order:   14:03:22 example.com/docs | Example Docs
  Paths:            14:03:22 example.com | Example
                    → 14:05:10 example.com/docs | Example Docs          (opened from the page above)
                      → 14:06:41 example.com/docs/api | API reference
                    14:04:02 news.example.org | News                     (a new start: typed or pasted)
abh_view.py [FILE.jsonl | FOLDER ...]   default: the whole BrowserHistory folder
  --view log|tree|both   which views (default both)
  --ext EXT              extension of the view file (default BROWSERHISTORY_VIEW_EXT, txt)
  --stdout               print instead of writing files
  --finished             only days before today whose view is missing or older than the history"""
import argparse, datetime, json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import abh_common as abh

TAGS = {"back": "back", "forward": "forward", "new tab": "new tab"}

def load(path):
    out = []
    with open(path, encoding="utf-8") as f:
        for n, line in enumerate(f, 1):
            line = line.strip()
            if not line:
                continue
            try:
                out.append(json.loads(line))
            except ValueError:
                out.append({"bad": n})
    out.sort(key=lambda e: e.get("ts_utc", ""))
    return out

def hhmmss(e):
    t = e.get("ts_local", "")
    return t[11:19] if len(t) >= 19 else t

def site(url):
    return url.split("://", 1)[-1] if url else "(no address)"

def line(e):
    if "bad" in e:
        return f"(line {e['bad']} of the history could not be read)"
    s = f"{hhmmss(e)} {site(e.get('url', ''))} | {e.get('title') or '(no title)'}"
    v = e.get("via", "")
    if v == "redirect" and e.get("requested"):
        s += f" [redirected from {site(e['requested'])}]"
    elif v in TAGS:
        s += f" [{TAGS[v]}]"
    return s

def tree(entries):
    ids = {e["id"]: e for e in entries if "id" in e}
    kids = {}
    roots = []
    for e in entries:
        p = e.get("from_id")
        if p and p in ids and p != e.get("id"):
            kids.setdefault(p, []).append(e)
        else:
            roots.append(e)
    out = []
    def walk(e, depth, seen):
        pre = "" if depth == 0 else "  " * (depth - 1) + "→ "
        s = line(e)
        if depth == 0 and e.get("from_id") and e.get("from"):
            s += f" (opened from {site(e['from'])}, earlier)"
        out.append(pre + s)
        for k in kids.get(e.get("id"), []):
            if k.get("id") not in seen:
                walk(k, depth + 1, seen | {k.get("id")})
    for r in roots:
        walk(r, 0, {r.get("id")})
    return out

def render(path, view):
    es = load(path)
    first = next((e for e in es if "ts_local" in e), {})
    tz = first.get("ts_local", "")[19:] or "local time"
    head = os.path.basename(path).rsplit(".", 1)[0]
    parts = [f"{head}", f"Times are local ({tz}). {len(es)} pages."]
    if view in ("log", "both"):
        parts += ["", "Pages in order", ""] + [line(e) for e in es]
    if view in ("tree", "both"):
        parts += ["", "Paths (a page under another was opened from it)", ""] + tree(es)
    return "\n".join(parts) + "\n"

def files(args):
    paths = args or [abh.LOG_DIR]
    for p in paths:
        if os.path.isdir(p):
            for root, _, names in os.walk(p):
                for n in sorted(names):
                    if n.endswith(".jsonl"):
                        yield os.path.join(root, n)
        elif p.endswith(".jsonl"):
            yield p

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("paths", nargs="*"); ap.add_argument("--view", default="both", choices=["log", "tree", "both"])
    ap.add_argument("--ext", default=abh.EXT); ap.add_argument("--stdout", action="store_true")
    ap.add_argument("--finished", action="store_true")
    a = ap.parse_args()
    today = abh.now().strftime("%Y%m%d")
    n = 0
    for f in sorted(files(a.paths)):
        out = f[:-len(".jsonl")] + "." + a.ext.lstrip(".")
        if a.finished:
            if os.path.basename(f)[:8] >= today:
                continue
            if os.path.exists(out) and os.path.getmtime(out) >= os.path.getmtime(f):
                continue
        text = render(f, a.view)
        if a.stdout:
            sys.stdout.write(text + "\n")
        else:
            tmp = out + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                fh.write(text)
            os.replace(tmp, out)
            print(out)
        n += 1
    if not n and not a.finished:
        print("no browser history found", file=sys.stderr)
    return 0

if __name__ == "__main__":
    sys.exit(main())
```

`scripts/harness.py`:

```python
#!/usr/bin/env python3
"""Neutral hook events: the one format every skill in this bundle reads, so no skill script knows any harness.
This file is the same in every skill (a copy each, so the skills stay independent).

The harness is described once, in <AgentSettings>/agent-harness.json, which the agent writes at install:
  capabilities  what the harness can do (hooks, blocking a call, telling sessions apart, detached processes)
  mapping       how to read its hook payloads and how to answer them (declarative, see the SKILL.md)
  or adapter    a script that does the same, for payloads a mapping can't describe
  samples       one payload per probe, used by the self-test
python3 -I harness.py selftest [--settings DIR]   check the description against the probes; prints PASS/FAIL lines
python3 -I harness.py show [--settings DIR] < payload.json   print the neutral event for one payload
python3 -I harness.py status [--settings DIR]     prints nothing when the description is in place and has passed

A neutral event: {"neutral": 1, "event": before_tool|after_tool|tool_failed|session_start|file_changed,
  "event_raw", "session", "agent_id", "tool", "kind": write|edit|read|shell|browser|other, "files": [{"path", "op",
  "to"}], "command", "url", "via", "input", "output" (text), "cwd", "call_id"}.
A decision: {"action": "deny"|"notify"|"none", "agent": text for the agent, "user": text for the user,
  "watch_paths": [...]}, turned into the harness's answer by reply()."""
import datetime, hashlib, json, os, re, subprocess, sys

V = 1
EVENTS = ("before_tool", "after_tool", "tool_failed", "session_start", "file_changed")
KINDS = ("write", "edit", "read", "shell", "browser", "other")
DEFAULT_CAPS = {"hooks": True, "can_block": False, "session_ids": "shared", "detached_processes": True,
                "user_messages": True}
PROBE_DIR = "/tmp/harness-probe"
# What each sample payload must turn into. "patch" and "browser" are needed only when the mapping lists such a tool.
PROBES = {
    "write": {"event": "before_tool", "kind": "write", "files": [(f"{PROBE_DIR}/new.txt", "write")]},
    "edit": {"event": "after_tool", "kind": "edit", "files": [(f"{PROBE_DIR}/a.txt", "edit")]},
    "shell": {"event": "before_tool", "kind": "shell", "command": f"cat {PROBE_DIR}/a.txt"},
    "session_start": {"event": "session_start"},
    "patch": {"event": "before_tool", "kind": "edit", "files": [(f"{PROBE_DIR}/a.txt", "edit"), (f"{PROBE_DIR}/b.txt", "add"),
                                                                (f"{PROBE_DIR}/c.txt", "delete")]},
    "browser": {"event": "after_tool", "kind": "browser", "output_has": "https://example.com/"},
}
OPTIONAL = {"patch": "patch", "browser": "browser"}   # probe -> what in the mapping makes it required

def path_of(settings_dir):
    return os.path.join(settings_dir, "agent-harness.json")

def load(settings_dir):
    try:
        with open(path_of(settings_dir), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None

def caps(h):
    c = dict(DEFAULT_CAPS)
    c.update((h or {}).get("capabilities") or {})
    return c

def get(obj, dotted):
    """A value by dotted path ("tool_input.file_path", "calls.0.name"); "" or "." means the object itself."""
    if not dotted or dotted == ".":
        return obj
    for part in str(dotted).split("."):
        if isinstance(obj, dict):
            obj = obj.get(part)
        elif isinstance(obj, list) and part.isdigit() and int(part) < len(obj):
            obj = obj[int(part)]
        else:
            return None
    return obj

def text_of(v):
    """A tool's output as text: a string, a list of content blocks, or a dict holding either."""
    if v is None:
        return ""
    if isinstance(v, str):
        return v
    if isinstance(v, list):
        return "\n".join(text_of(x) for x in v)
    if isinstance(v, dict):
        if isinstance(v.get("text"), str):
            return v["text"]
        for k in ("content", "result", "output", "stdout"):
            if k in v:
                return text_of(v[k])
        return json.dumps(v, ensure_ascii=False)
    return str(v)

def tool_spec(tools, name):
    if not name:
        return None
    if name in tools:
        return tools[name]
    for k, spec in tools.items():
        if k.startswith("re:") and re.fullmatch(k[3:], name):
            return spec
    return None

def parse_patch(text):
    """Files a patch touches: the "*** Update File:" envelope (Codex's apply_patch) or a unified/git diff."""
    out, cur = [], None
    for line in (text or "").splitlines():
        m = re.match(r"^\*\*\* (Add|Update|Delete) File: (.+)$", line)
        if m:
            cur = {"path": m.group(2).strip(), "op": {"Add": "add", "Update": "edit", "Delete": "delete"}[m.group(1)]}
            out.append(cur)
            continue
        m = re.match(r"^\*\*\* Move to: (.+)$", line)
        if m and cur:
            cur["op"], cur["to"] = "rename", m.group(1).strip()
            continue
    if out:
        return out
    old = None
    for line in (text or "").splitlines():
        if line.startswith("--- "):
            old = line[4:].split("\t")[0].strip()
        elif line.startswith("+++ ") and old is not None:
            new = line[4:].split("\t")[0].strip()
            strip = lambda p: p[2:] if p[:2] in ("a/", "b/") else p
            if new == "/dev/null":
                out.append({"path": strip(old), "op": "delete"})
            elif old == "/dev/null":
                out.append({"path": strip(new), "op": "add"})
            elif strip(old) != strip(new):
                out.append({"path": strip(old), "op": "rename", "to": strip(new)})
            else:
                out.append({"path": strip(new), "op": "edit"})
            old = None
    return out

def _abs(p, cwd):
    if not p:
        return p
    p = os.path.expanduser(str(p))
    return os.path.normpath(p if os.path.isabs(p) else os.path.join(cwd or os.getcwd(), p))

def run_adapter(h, settings_dir, args, data):
    a = h["adapter"]
    a = a if os.path.isabs(a) else os.path.join(settings_dir, a)
    r = subprocess.run([sys.executable, "-I", a] + args, input=data, capture_output=True, text=True, timeout=10)
    if r.returncode != 0:
        raise RuntimeError(f"adapter {os.path.basename(a)} exited {r.returncode}: {r.stderr.strip()[:300]}")
    return r.stdout

def read_payload(text, h):
    """A hook's stdin as a payload: JSON, or the text itself when an adapter reads a format that isn't JSON."""
    if h and h.get("adapter"):
        try:
            return json.loads(text)
        except ValueError:
            return text
    return json.loads(text)

def to_neutral(raw, h, settings_dir=""):
    """The neutral event for one hook payload, or None when the description doesn't cover it."""
    if isinstance(raw, dict) and raw.get("neutral") == V:
        return raw
    if not h:
        return None
    if h.get("adapter"):
        out = run_adapter(h, settings_dir, [], raw if isinstance(raw, str) else json.dumps(raw))
        n = json.loads(out) if out.strip() else None
        return n if isinstance(n, dict) and n.get("event") in EVENTS else None
    m = h.get("mapping") or {}
    ev_raw = get(raw, m.get("event_field", "event"))
    event = (m.get("events") or {}).get(str(ev_raw)) if ev_raw is not None else None
    if event not in EVENTS:
        return None
    n = {"neutral": V, "event": event, "event_raw": ev_raw}
    for k, p in (m.get("fields") or {}).items():
        n[k] = get(raw, p)
    n["input"] = n.get("input") if isinstance(n.get("input"), (dict, str)) else {}
    cwd = n.get("cwd") or os.getcwd()
    n["cwd"] = cwd
    tool = str(n.get("tool") or "")
    n["tool"] = tool
    spec = tool_spec(m.get("tools") or {}, tool) or {}
    n["kind"] = spec.get("kind", "other") if spec else ("other" if tool else "")
    inp = n["input"]
    files = []
    for key in ("path", "paths"):
        if key in spec:
            v = get(inp, spec[key])
            for p in (v if isinstance(v, list) else [v]):
                if p:
                    files.append({"path": _abs(p, cwd), "op": spec.get("op", "write" if n["kind"] == "write" else n["kind"])})
    if "patch" in spec:
        for f in parse_patch(text_of(get(inp, spec["patch"]))):
            f["path"] = _abs(f["path"], cwd)
            if f.get("to"):
                f["to"] = _abs(f["to"], cwd)
            files.append(f)
    if event == "file_changed" and m.get("changed_path_field"):
        p = get(raw, m["changed_path_field"])
        if p:
            files.append({"path": _abs(p, cwd), "op": "edit"})
    n["files"] = files
    if "command" in spec:
        n["command"] = text_of(get(inp, spec["command"]))
    if "url" in spec:
        n["url"] = get(inp, spec["url"])
    if "via" in spec:
        n["via"] = spec["via"]
    n["output"] = text_of(n.get("output"))
    n["session"] = str(n.get("session") or "")
    return n

def actor(n, c):
    """Who a read or write belongs to, when the harness tells sessions apart; None means one shared mark."""
    if c.get("session_ids") != "distinct":
        return None
    return f"{n.get('session', '')}/{n.get('agent_id') or ''}"

def _render(t, d):
    if isinstance(t, str):
        if t == "{watch_paths}":
            return d.get("watch_paths") or None
        s = t
        for k in ("agent", "user", "event_raw"):
            s = s.replace("{" + k + "}", str(d.get(k) or ""))
        return s or None
    if isinstance(t, dict):
        out = {}
        for k, v in t.items():
            r = _render(v, d)
            if r not in (None, {}, []):
                out[k] = r
        return out
    if isinstance(t, list):
        return [x for x in (_render(v, d) for v in t) if x not in (None, {}, [])]
    return t

def reply(decision, h, n, settings_dir=""):
    """(stdout, stderr, exit code) answering the harness. Blocking falls back to a notice where it can't block."""
    d = dict(decision or {})
    action = d.get("action") or "none"
    if action == "deny" and not caps(h).get("can_block"):
        action = "notify"
    d["event_raw"] = (n or {}).get("event_raw", "")
    if action == "none" and not d.get("watch_paths"):
        return "", "", 0
    if h and h.get("adapter"):
        out = run_adapter(h, settings_dir, ["--reply"], json.dumps(dict(d, action=action, event=(n or {}).get("event"))))
        r = json.loads(out or "{}")
        return r.get("stdout", ""), r.get("stderr", ""), int(r.get("exit", 0))
    reps = ((h or {}).get("mapping") or {}).get("replies") or {}
    ev = (n or {}).get("event", "")
    t = reps.get(f"{action}:{ev}") or reps.get(action) or {}
    body = _render(t.get("stdout"), d) if "stdout" in t else None
    stdout = json.dumps(body, ensure_ascii=False) if isinstance(body, (dict, list)) and body else (body or "")
    stderr = _render(t.get("stderr"), d) or "" if "stderr" in t else ""
    return stdout, stderr, int(t.get("exit", 0))

def emit(out):
    stdout, stderr, code = out
    if stdout:
        print(stdout)
    if stderr:
        print(stderr, file=sys.stderr)
    return code

def note_unmapped(state_dir, raw, h):
    """Count payloads the description didn't cover (event and tool names only, never content)."""
    try:
        m = (h or {}).get("mapping") or {}
        ev = get(raw, m.get("event_field", "hook_event_name")) if isinstance(raw, dict) else None
        os.makedirs(state_dir, exist_ok=True)
        p = os.path.join(state_dir, "unmapped.log")
        if os.path.exists(p) and os.path.getsize(p) > 200_000:
            return
        with open(p, "a", encoding="utf-8") as f:
            f.write(f"{datetime.datetime.now().astimezone().isoformat(timespec='seconds')} "
                    f"{'no agent-harness.json' if not h else 'unmapped'} event={str(ev)[:60]!r} keys={sorted(raw)[:12] if isinstance(raw, dict) else type(raw).__name__}\n")
    except Exception:
        pass

def digest(h):
    keep = {k: h.get(k) for k in ("capabilities", "mapping", "adapter", "samples")}
    return hashlib.sha256(json.dumps(keep, sort_keys=True).encode()).hexdigest()[:16]

def selftest(settings_dir):
    """Run every probe; return (passed, lines). Writes agent-harness.selftest.json when everything passes."""
    h = load(settings_dir)
    lines = []
    if not h:
        return False, [f"FAIL no {path_of(settings_dir)}"]
    samples = h.get("samples") or {}
    tools = ((h.get("mapping") or {}).get("tools") or {}).values()
    need = set(PROBES) - set(OPTIONAL)
    if any("patch" in t for t in tools) or "patch" in samples:
        need.add("patch")
    if any(t.get("kind") == "browser" for t in tools) or "browser" in samples:
        need.add("browser")
    if h.get("adapter"):
        need |= {k for k in OPTIONAL if k in samples}
    ok = True
    for name in sorted(need):
        want = PROBES[name]
        if name not in samples:
            lines.append(f"FAIL {name}: no sample payload"); ok = False; continue
        try:
            n = to_neutral(samples[name], h, settings_dir)
        except Exception as e:
            lines.append(f"FAIL {name}: {type(e).__name__}: {e}"); ok = False; continue
        bad = []
        if not n:
            bad.append("not recognised (event name not in mapping.events?)")
        else:
            if n.get("event") != want["event"]:
                bad.append(f"event {n.get('event')!r}, want {want['event']!r}")
            if n.get("session") != "probe-session":
                bad.append(f"session {n.get('session')!r}, want 'probe-session'")
            if "kind" in want and n.get("kind") != want["kind"]:
                bad.append(f"kind {n.get('kind')!r}, want {want['kind']!r}")
            if "files" in want:
                got = sorted((f["path"], f["op"]) for f in n.get("files", []))
                exp = sorted(want["files"])
                if name in ("write", "edit"):     # a whole-file tool may call it write or edit
                    got = sorted(p for p, _ in got); exp = sorted(p for p, _ in exp)
                if got != exp:
                    bad.append(f"files {got}, want {exp}")
            if "command" in want and (n.get("command") or "").strip() != want["command"]:
                bad.append(f"command {n.get('command')!r}, want {want['command']!r}")
            if "output_has" in want and want["output_has"] not in (n.get("output") or ""):
                bad.append("output doesn't hold the page address")
        if not bad and name in ("write", "session_start"):
            for action in ("deny", "notify"):
                if action == "deny" and not caps(h).get("can_block"):
                    continue
                try:
                    so, se, code = reply({"action": action, "agent": "PROBE-AGENT", "user": "PROBE-USER"}, h, n, settings_dir)
                except Exception as e:
                    bad.append(f"{action} answer: {type(e).__name__}: {e}"); continue
                both = so + se
                if "PROBE-AGENT" not in both:
                    bad.append(f"{action} answer doesn't carry the text for the agent")
                if caps(h).get("user_messages") and "PROBE-USER" not in both:
                    bad.append(f"{action} answer doesn't carry the text for the user")
                if action == "deny" and code == 0 and "PROBE-AGENT" not in so:
                    bad.append("deny answer neither exits non-zero nor says deny in its output")
        if bad:
            ok = False
            lines.append(f"FAIL {name}: " + "; ".join(bad))
        else:
            lines.append(f"PASS {name}")
    if ok:
        rec = {"digest": digest(h), "passed": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
               "harness": h.get("harness", "")}
        tmp = path_of(settings_dir) + ".selftest.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(rec, f)
        os.replace(tmp, os.path.join(settings_dir, "agent-harness.selftest.json"))
    return ok, lines

def status(settings_dir, hooks_wanted=True):
    """Install-check lines for the harness description; empty when it is in place and has passed."""
    h = load(settings_dir)
    if h is None:
        if os.path.exists(path_of(settings_dir)):
            return ["TODO: agent-harness.json can't be read as JSON: fix it, then run harness.py selftest"]
        return [f"TODO: describe this harness in {path_of(settings_dir)} (see the Harness section), then run harness.py selftest"]
    try:
        rec = json.load(open(os.path.join(settings_dir, "agent-harness.selftest.json"), encoding="utf-8"))
    except (OSError, ValueError):
        rec = {}
    if rec.get("digest") != digest(h):
        return ["TODO: run harness.py selftest (agent-harness.json is new or changed since it last passed)"]
    return []

def main():
    a = sys.argv[1:]
    sd = a[a.index("--settings") + 1] if "--settings" in a else os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    if a[:1] == ["selftest"]:
        ok, lines = selftest(sd)
        print("\n".join(lines))
        print("selftest passed" if ok else "selftest failed: fix agent-harness.json, or use a template (see the Harness section)")
        return 0 if ok else 1
    if a[:1] == ["show"]:
        h = load(sd)
        n = to_neutral(json.loads(sys.stdin.read()), h, sd)
        print(json.dumps(n, indent=2, ensure_ascii=False) if n else "not recognised")
        return 0 if n else 1
    if a[:1] == ["status"]:
        lines = status(sd)
        print("\n".join(lines)) if lines else None
        return 10 if lines else 0
    print(__doc__)
    return 2

if __name__ == "__main__":
    sys.exit(main())
```

`scripts/harness_adapter_template.py`:

```python
#!/usr/bin/env python3
"""Adapter template, for a harness whose hook payloads a mapping in agent-harness.json can't describe (not JSON,
several events in one payload, values that need working out). Fill in the two functions, save it beside
agent-harness.json, and set "adapter": "<file name>" there in place of "mapping". Keep "capabilities" and
"samples"; the self-test runs the samples through this file.
  stdin = one raw payload              -> stdout = one neutral event as JSON (or nothing to skip it)
  --reply, stdin = a decision as JSON  -> stdout = {"stdout": ..., "stderr": ..., "exit": n} for the harness"""
import json, sys

def to_neutral(raw_text):
    raw = json.loads(raw_text)                      # change if the payload isn't JSON
    # Fill in. Required: event (before_tool | after_tool | tool_failed | session_start | file_changed) and session.
    # For tool events: tool, kind (write | edit | read | shell | browser | other), files [{"path", "op", "to"}]
    # (op: write | edit | add | delete | rename), command (shell), url (browser), output (text), cwd, call_id.
    return {"neutral": 1, "event": None, "session": "", "tool": "", "kind": "other", "files": [],
            "command": "", "output": "", "cwd": "", "call_id": "", "event_raw": ""}

def from_decision(d):
    # d: {"action": "deny" | "notify" | "none", "agent": text, "user": text, "event": ..., "event_raw": ...,
    #     "watch_paths": [...]}. Return what the hook should print and its exit code. Fill in.
    text = "\n\n".join(x for x in (d.get("agent"), d.get("user")) if x)
    if d["action"] == "deny":
        return {"stdout": "", "stderr": text, "exit": 2}     # many harnesses read exit 2 + stderr as "don't run it"
    if d["action"] == "notify":
        return {"stdout": text, "stderr": "", "exit": 0}
    return {"stdout": "", "stderr": "", "exit": 0}

if __name__ == "__main__":
    data = sys.stdin.read()
    if "--reply" in sys.argv:
        print(json.dumps(from_decision(json.loads(data))))
    else:
        n = to_neutral(data)
        if n and n.get("event"):
            print(json.dumps(n))
```

`scripts/harness_claude_code.json`:

```json
{
  "harness": "claude-code",
  "note": "Template for Claude Code. Copy to <AgentSettings>/agent-harness.json only if your own description fails the self-test. session_ids is 'shared' because subagents' hook payloads are assumed to carry the parent's session_id (not checked).",
  "capabilities": {"hooks": true, "can_block": true, "session_ids": "shared", "detached_processes": true, "user_messages": true},
  "mapping": {
    "event_field": "hook_event_name",
    "events": {"PreToolUse": "before_tool", "PostToolUse": "after_tool", "PostToolUseFailure": "tool_failed",
               "SessionStart": "session_start", "FileChanged": "file_changed"},
    "fields": {"session": "session_id", "agent_id": "agent_id", "tool": "tool_name", "input": "tool_input",
               "output": "tool_response", "cwd": "cwd", "call_id": "tool_use_id", "source": "source"},
    "changed_path_field": "file_path",
    "tools": {
      "Write": {"kind": "write", "path": "file_path"},
      "Edit": {"kind": "edit", "path": "file_path"},
      "MultiEdit": {"kind": "edit", "path": "file_path"},
      "NotebookEdit": {"kind": "edit", "path": "notebook_path"},
      "Read": {"kind": "read", "path": "file_path"},
      "Bash": {"kind": "shell", "command": "command"},
      "PowerShell": {"kind": "shell", "command": "command"},
      "re:mcp__.*browser.*|mcp__claude-in-chrome__.*|mcp__playwright__.*": {"kind": "browser", "url": "url"}
    },
    "replies": {
      "deny": {"stdout": {"hookSpecificOutput": {"hookEventName": "{event_raw}", "permissionDecision": "deny",
                                                 "permissionDecisionReason": "{agent}"}, "systemMessage": "{user}"}},
      "notify": {"stdout": {"hookSpecificOutput": {"hookEventName": "{event_raw}", "additionalContext": "{agent}",
                                                   "watchPaths": "{watch_paths}"}, "systemMessage": "{user}"}},
      "none:file_changed": {"stdout": {"watchPaths": "{watch_paths}"}},
      "none": {"stdout": {"hookSpecificOutput": {"hookEventName": "{event_raw}", "watchPaths": "{watch_paths}"}}}
    }
  },
  "samples": {
    "write": {"session_id": "probe-session", "hook_event_name": "PreToolUse", "tool_name": "Write", "cwd": "/tmp/harness-probe",
              "tool_input": {"file_path": "/tmp/harness-probe/new.txt", "content": "probe"}, "tool_use_id": "toolu_probe_1"},
    "edit": {"session_id": "probe-session", "hook_event_name": "PostToolUse", "tool_name": "Edit", "cwd": "/tmp/harness-probe",
             "tool_input": {"file_path": "/tmp/harness-probe/a.txt", "old_string": "a", "new_string": "b"},
             "tool_response": {"filePath": "/tmp/harness-probe/a.txt"}, "tool_use_id": "toolu_probe_2"},
    "shell": {"session_id": "probe-session", "hook_event_name": "PreToolUse", "tool_name": "Bash", "cwd": "/tmp/harness-probe",
              "tool_input": {"command": "cat /tmp/harness-probe/a.txt"}, "tool_use_id": "toolu_probe_3"},
    "session_start": {"session_id": "probe-session", "hook_event_name": "SessionStart", "source": "startup", "cwd": "/tmp/harness-probe"},
    "browser": {"session_id": "probe-session", "hook_event_name": "PostToolUse", "tool_name": "mcp__remote-browser__browser_navigate",
                "tool_input": {"url": "https://example.com/"}, "cwd": "/tmp/harness-probe",
                "tool_response": "### Page\n- Page URL: https://example.com/\n- Page Title: Example Domain\n"}
  }
}
```
