# file-changelog: scripts

The text of every script in `scripts/`, for when that folder is missing. Save each one into `AgentSettings/file-changelog/scripts/` under the name given, exactly as written.

`scripts/fc_check.py`:

```python
#!/usr/bin/env python3
"""Check watched files by hand, from a start item, or from an agent without hooks.
Usage: fc_check.py --all [--trigger sessionstart] [--quiet]
       fc_check.py --before <path> [...]   before the agent writes: logs outside changes first
       fc_check.py --after <path> [...]    after the agent's write: logs the agent's change
       fc_check.py --read <path> [...]     after the agent reads: its copy is current again
       fc_check.py <path> [...] [--trigger manual]
--pending and --done still work as old names for --before and --after.
Exit 0 = fine, 1 = some files had errors,
     3 = (--before only) a file changed outside the agent since it last read it: the output says
         what to tell the user (TELL USER:) and how to go on; read the file again before writing."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fc_common as fc

args = sys.argv[1:]
trigger = None
if "--trigger" in args:
    i = args.index("--trigger"); trigger = args[i + 1]; del args[i:i + 2]
quiet = "--quiet" in args
before = "--before" in args or "--pending" in args
after = "--after" in args or "--done" in args
read = "--read" in args
paths = [a for a in args if not a.startswith("--")]
trigger = trigger or ("prewrite" if before else "agentwrite" if after else "read" if read else
                      "sessionstart" if "--all" in args else "manual")
stale = []
if "--all" in args:
    res = fc.check_all(trigger)
else:
    res = {}
    for p in paths:
        try:
            k = fc.check(p, trigger, auto_watch=not read or fc.WATCH_ON_READ)
        except Exception as e:
            k = f"error: {e}"
        st = fc.load_state(p)
        if before:
            if st and st.get("stale") and fc.GUARD != "off":
                stale.append(p)
            if not (stale and stale[-1] == p and fc.GUARD == "block"):
                fc.mark_pending(p)
        if after:
            fc.clear_pending(p)
        if read:
            fc.mark_seen(p)
        if k:
            res[fc.norm_path(p)] = k
errors = {p: k for p, k in res.items() if k.startswith("error")}
for p, k in errors.items():
    fc.log_error(f"check {p}: {k}")
if not quiet:
    if res:
        counts = {}
        for k in res.values():
            counts[k.split(":")[0]] = counts.get(k.split(":")[0], 0) + 1
        print("file-changelog: " + ", ".join(f"{n} {k}" for k, n in sorted(counts.items())))
    else:
        print("file-changelog: no changes")
for p in stale:
    agent, user = fc.stale_messages(p)
    first = fc.take_notice(p)
    print(f"STALE: {fc.norm_path(p)}")
    print(agent.replace("The user has been told:", "Tell the user:" if first else "The user was already told:", 1))
    if first:
        print("TELL USER: " + user)
for p, k in errors.items():
    print(f"ERROR: {p}: {k}", file=sys.stderr)
sys.exit(1 if errors else 3 if stale and fc.GUARD == "block" else 0)
```

`scripts/fc_common.py`:

```python
"""file-changelog: settings and helpers, imported only by this skill's own scripts.

Layout once installed (all paths can be overridden in .env):
  <home>/AgentSettings/file-changelog/   settings: .env, ignore.conf, protocol.md, MANIFEST, scripts/
  <home>/FileChanges/.state/             watch list, snapshot store, pending markers, notices
  changelogs: beside each watched file in FileChanges/<name-ext>_<hash>/ (LOCATION=beside, default)
              or all in <home>/FileChanges/<name-ext>_<hash>/ (LOCATION=central)"""
import datetime, difflib, fnmatch, gzip, hashlib, json, os, re, subprocess, time
from zoneinfo import ZoneInfo

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL_DIR = os.path.dirname(HERE)                      # AgentSettings/file-changelog

def _load_env():
    """Read KEY=value lines from the skill's .env, then let environment variables override."""
    path = os.environ.get("FILECHANGELOG_ENV") or os.path.join(SKILL_DIR, ".env")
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
    vals.update({k: v for k, v in os.environ.items()
                 if k.startswith("FILECHANGELOG_") or k in ("AGENT_SETTINGS_DIR", "AGENT_HOME")})
    return vals

CFG = _load_env()
def cfg(key, default=""):
    return CFG.get(key, default)

ENV_FILE = os.environ.get("FILECHANGELOG_ENV") or os.path.join(SKILL_DIR, ".env")
SETTINGS_DIR = os.path.abspath(cfg("AGENT_SETTINGS_DIR", os.path.dirname(SKILL_DIR)))   # AgentSettings
HOME_DIR = os.path.abspath(cfg("AGENT_HOME", os.path.dirname(SETTINGS_DIR)))           # holds Logs/, FileChanges/
ROOT = os.path.abspath(cfg("FILECHANGELOG_DIR", os.path.join(HOME_DIR, "FileChanges")))
STATE = os.path.abspath(cfg("FILECHANGELOG_STATE", os.path.join(ROOT, ".state")))
WATCH_DIR = os.path.join(STATE, "watch")       # one JSON per watched file (no shared list to clobber)
PENDING_DIR = os.path.join(STATE, "pending")   # an agent write is in progress for this file
NOTICES = os.path.join(STATE, "notices.txt")   # deletes/renames waiting to be shown at the next start
MANIFEST = os.path.join(SKILL_DIR, "MANIFEST")  # append-only list of changelog folders, for backups
PROTOCOL = os.path.join(SKILL_DIR, "protocol.md")
IGNORE_CONF = os.path.join(SKILL_DIR, "ignore.conf")
LOG_DIRNAME = "FileChanges"

AGENT = cfg("FILECHANGELOG_AGENT", "ClaudeCode")
SESSION = cfg("FILECHANGELOG_SESSION", "session")
ROLE = cfg("FILECHANGELOG_ROLE", "main")
TZ = cfg("FILECHANGELOG_TZ", "")
REDACT = cfg("FILECHANGELOG_REDACT", "1") == "1"            # on until the user chooses at install
LOCATION = cfg("FILECHANGELOG_LOCATION", "beside")          # beside | central
STORE = cfg("FILECHANGELOG_STORE", "auto")                   # auto | git | gzip
GZIP_KEEP = int(cfg("FILECHANGELOG_GZIP_KEEP", "5"))        # versions kept per file without git
DIFF_UNDER = int(cfg("FILECHANGELOG_DIFF_UNDER", "65536"))  # without git: files up to this size keep older versions as diffs
GUARD = cfg("FILECHANGELOG_GUARD", "block")                  # block | warn | off  (agent writes over outside edits)
BASH_GUARD = cfg("FILECHANGELOG_BASH_GUARD", "warn")         # warn | off  (shell commands that name a changed file)
NOTIFY_DELETES = cfg("FILECHANGELOG_NOTIFY_DELETES", "startup")  # startup | silent
WATCH_ON_READ = cfg("FILECHANGELOG_WATCH_ON_READ", "0") == "1"
MAX_DIFF_LINES = int(cfg("FILECHANGELOG_MAX_DIFF_LINES", "400"))
MAX_TEXT_BYTES = int(cfg("FILECHANGELOG_MAX_TEXT_BYTES", "2000000"))  # bigger files: checksum only
PENDING_TTL = int(cfg("FILECHANGELOG_PENDING_TTL", "300"))
RENAME_SCAN = [p for p in cfg("FILECHANGELOG_RENAME_SCAN", os.environ.get("CLAUDE_PROJECT_DIR", os.getcwd())).split(os.pathsep) if p]
RENAME_SCAN_LIMIT = int(cfg("FILECHANGELOG_RENAME_SCAN_LIMIT", "20000"))
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", LOG_DIRNAME}
NOTICE = cfg("FILECHANGELOG_NOTICE", "I noticed you made edits to {file}. Don't worry, they were preserved. "
                                     "If you didn't make them, the changelog has the earlier version and I can revert it.")
DEFAULT_PROTOCOL = ("Read the file again and make your change on top of the current version. Keep the user's "
                    "edits unless they asked you to undo them. If your change conflicts with theirs, ask the user.")
# Triggers where a change can't be the agent's own: a change found here means the agent's copy may be stale.
OUTSIDE = {"prewrite", "before shell", "read", "sessionstart", "external", "manual"}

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
    if not REDACT or not isinstance(text, str):
        return text
    for p, r in SECRET_PATTERNS:
        text = re.sub(p, r, text)
    return text

def now():
    return datetime.datetime.now(ZoneInfo(TZ)) if TZ else datetime.datetime.now().astimezone()

def utc_now():
    return now().astimezone(datetime.timezone.utc).isoformat(timespec="seconds")

def slug(s):
    return re.sub(r"[\s/\\]+", "-", str(s).strip()).lower()

def writer_name(sess_id=""):
    w = "main" if ROLE == "main" else f"{slug(ROLE)}-{slug(sess_id or 'unknown')}"
    return re.sub(r"[^\w\-]", "_", w)

def norm_path(p):
    return os.path.realpath(os.path.abspath(os.path.expanduser(p)))

def pkey(path):
    return hashlib.sha1(norm_path(path).encode("utf-8")).hexdigest()[:8]

def name_ext(path):
    base = os.path.basename(path)
    stem, ext = os.path.splitext(base)
    if not stem:                       # dotfiles like .env
        stem, ext = base, ""
    return re.sub(r"[^\w\-]", "_", stem), re.sub(r"[^\w\-]", "_", ext.lstrip("."))

def log_base(path):
    return ROOT if LOCATION == "central" else os.path.join(os.path.dirname(norm_path(path)), LOG_DIRNAME)

def log_folder(path):
    stem, ext = name_ext(path)
    return os.path.join(log_base(path), f"{stem}-{ext}_{pkey(path)}" if ext else f"{stem}_{pkey(path)}")

def day_file(path, t, writer=None):
    stem, ext = name_ext(path)
    base = f"{t:%Y%m%d}_{stem}-{ext}" if ext else f"{t:%Y%m%d}_{stem}"
    return os.path.join(log_folder(path), f"{t:%Y-%m}", base + (f".w-{writer}" if writer else "") + ".md")

def is_ours(path):
    """Our own files are never watched: settings, state, and any changelog folder."""
    p = norm_path(path)
    for d in (ROOT, STATE, SKILL_DIR):
        if p == d or p.startswith(d + os.sep):
            return True
    return LOG_DIRNAME in p.split(os.sep)[:-1]

def append_line(path, line):
    """Append one line with a single write, without reading the file."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
    try:
        os.write(fd, (line.rstrip("\n") + "\n").encode("utf-8"))
    finally:
        os.close(fd)

def manifest_add(folder):
    append_line(MANIFEST, folder)

# ---------- reading files ----------
def read_file(path):
    try:
        with open(path, "rb") as f:
            return True, f.read()
    except (FileNotFoundError, IsADirectoryError, NotADirectoryError):
        return False, b""

def is_binary(data):
    if len(data) > MAX_TEXT_BYTES or b"\0" in data[:8192]:
        return True
    try:
        data.decode("utf-8")
        return False
    except UnicodeDecodeError:
        return True

def sha256(data):
    return hashlib.sha256(data).hexdigest()

# ---------- watch state ----------
def state_path(path):
    return os.path.join(WATCH_DIR, pkey(path) + ".json")

def load_state(path):
    try:
        with open(state_path(path), encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, ValueError):
        return None

def save_state(st):
    os.makedirs(WATCH_DIR, exist_ok=True)
    tmp = state_path(st["path"]) + f".tmp{os.getpid()}"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=1)
    os.replace(tmp, state_path(st["path"]))   # atomic: a reader never sees half a file

def all_states():
    out = []
    if os.path.isdir(WATCH_DIR):
        for fn in sorted(os.listdir(WATCH_DIR)):
            if fn.endswith(".json"):
                try:
                    with open(os.path.join(WATCH_DIR, fn), encoding="utf-8") as f:
                        out.append(json.load(f))
                except (OSError, ValueError):
                    pass
    return out

def mark_pending(path):
    os.makedirs(PENDING_DIR, exist_ok=True)
    with open(os.path.join(PENDING_DIR, pkey(path)), "w") as f:
        f.write(str(time.time()))

def clear_pending(path):
    try:
        os.remove(os.path.join(PENDING_DIR, pkey(path)))
    except FileNotFoundError:
        pass

def is_pending(path):
    p = os.path.join(PENDING_DIR, pkey(path))
    try:
        return time.time() - os.path.getmtime(p) < PENDING_TTL
    except FileNotFoundError:
        return False

# ---------- snapshot store: hidden git repo, or the last few gzipped copies per file ----------
GIT_DIR = os.path.join(STATE, "snapshots.git")
SHADOW = os.path.join(STATE, "shadow")
_GIT = ["git", "-c", "user.name=file-changelog", "-c", "user.email=file-changelog@localhost", "--git-dir", GIT_DIR]

def _git_ok():
    try:
        subprocess.run(["git", "--version"], capture_output=True, check=True)
        return True
    except (OSError, subprocess.CalledProcessError):
        return False

def store_kind():
    if STORE in ("git", "gzip"):
        return STORE
    return "git" if _git_ok() else "gzip"

def _git(*args, inp=None):
    r = subprocess.run(_GIT + list(args), input=inp, capture_output=True, check=True)
    return r.stdout.decode().strip()

def _rdelta(newer, older):
    """A reverse diff: how to get `older` back from `newer`, by lines. Copies from newer are line ranges."""
    a, b = newer.splitlines(keepends=True), older.splitlines(keepends=True)
    ops = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag == "equal":
            ops.append(["c", i1, i2])
        elif j2 > j1:
            ops.append(["i", b"".join(b[j1:j2]).decode("latin-1")])   # latin-1 keeps every byte as is
    return gzip.compress(json.dumps(ops).encode("ascii"))

def _apply_rdelta(newer, delta):
    a, out = newer.splitlines(keepends=True), []
    for op in json.loads(gzip.decompress(delta)):
        out.append(b"".join(a[op[1]:op[2]]) if op[0] == "c" else op[1].encode("latin-1"))
    return b"".join(out)

class _DirLock:
    """One writer at a time per file's version folder (POSIX; elsewhere no lock)."""
    def __init__(self, d):
        self.path = os.path.join(d, ".lock")
    def __enter__(self):
        self.fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            import fcntl
            fcntl.flock(self.fd, fcntl.LOCK_EX)
        except ImportError:
            pass
        return self
    def __exit__(self, *exc):
        os.close(self.fd)

def _versions(d):
    """[(ns, filename)] oldest first: <ns>.gz is a full copy, <ns>.rd.gz a reverse diff from the next newer one."""
    out = []
    for n in os.listdir(d):
        if n.endswith(".rd.gz") or (n.endswith(".gz") and n[:-3].isdigit()):
            out.append((int(n.split(".")[0]), n))
    return sorted(out)

def _read_gz(p):
    with gzip.open(p, "rb") as f:
        return f.read()

def _write_atomic(p, raw):
    tmp = p + f".tmp{os.getpid()}"
    with open(tmp, "wb") as f:
        f.write(raw)
    os.replace(tmp, p)

def store_put(path, data, note):
    """Save data as the newest snapshot of path. Returns a ref for store_get."""
    k = pkey(path)
    if store_kind() == "git":
        if not os.path.isdir(GIT_DIR):
            os.makedirs(GIT_DIR, exist_ok=True)
            subprocess.run(["git", "init", "--bare", "-q", GIT_DIR], check=True)
        blob = _git("hash-object", "-w", "--stdin", inp=data)
        tree = _git("mktree", inp=f"100644 blob {blob}\tcontent\n".encode())
        ref = f"refs/fc/{k}"
        prev = subprocess.run(_GIT + ["rev-parse", "-q", "--verify", ref], capture_output=True).stdout.decode().strip()
        commit = _git("commit-tree", tree, *(["-p", prev] if prev else []), "-m", f"{note}\n\n{norm_path(path)}")
        _git("update-ref", ref, commit)
        return "git:" + commit
    d = os.path.join(SHADOW, k)
    os.makedirs(d, exist_ok=True)
    with _DirLock(d):
        vers = _versions(d)
        ns = max(time.time_ns(), vers[-1][0] + 1 if vers else 0)
        name = f"{ns}.gz"
        _write_atomic(os.path.join(d, name), gzip.compress(data))
        with open(os.path.join(d, f"{ns}.note"), "w", encoding="utf-8") as f:
            f.write(note)
        # Small files: the version before this one becomes a diff from this one (cheap to rebuild, small to keep).
        if vers and vers[-1][1].endswith(".gz") and not vers[-1][1].endswith(".rd.gz"):
            pns, pname = vers[-1]
            prev = _read_gz(os.path.join(d, pname))
            if max(len(prev), len(data)) <= DIFF_UNDER:
                _write_atomic(os.path.join(d, f"{pns}.rd.gz"), _rdelta(data, prev))
                os.remove(os.path.join(d, pname))
        vers = _versions(d)
        for ons, oname in (vers[:-GZIP_KEEP] if GZIP_KEEP > 0 else []):   # oldest first; nothing depends on them
            for fn in (oname, f"{ons}.note"):
                try:
                    os.remove(os.path.join(d, fn))
                except FileNotFoundError:
                    pass
    return f"gz:{k}/{name}"

def store_get(ref):
    if not ref:
        return b""
    if ref.startswith("git:"):
        return subprocess.run(_GIT + ["cat-file", "blob", ref[4:] + ":content"], capture_output=True, check=True).stdout
    k, name = ref[3:].split("/", 1)
    d, want = os.path.join(SHADOW, k), int(name.split(".")[0])
    vers = _versions(d)
    idx = [i for i, (ns, _) in enumerate(vers) if ns == want]
    if not idx:
        raise FileNotFoundError(f"version {name} of {k} is no longer kept")
    i = idx[0]
    j = next(x for x in range(i, len(vers)) if not vers[x][1].endswith(".rd.gz"))   # nearest full copy at or after it
    data = _read_gz(os.path.join(d, vers[j][1]))
    for x in range(j - 1, i - 1, -1):                                               # walk back one diff at a time
        with open(os.path.join(d, vers[x][1]), "rb") as f:
            data = _apply_rdelta(data, f.read())
    return data

def store_copy(ref, new_path, note):
    """After a rename: carry the old snapshot over to the new path."""
    return store_put(new_path, store_get(ref), note) if ref else None

def history(path):
    """Saved versions of path, newest first: [(ref, utc time, note)]."""
    k, out = pkey(path), []
    if os.path.isdir(GIT_DIR):
        r = subprocess.run(_GIT + ["log", "--format=%H%x09%cI%x09%s", f"refs/fc/{k}"], capture_output=True, text=True)
        for line in r.stdout.splitlines():
            h, t, s = line.split("\t", 2)
            out.append(("git:" + h, t, s))
    d = os.path.join(SHADOW, k)
    if os.path.isdir(d):
        for ns, n in reversed(_versions(d)):
            t = datetime.datetime.fromtimestamp(ns / 1e9, datetime.timezone.utc).isoformat(timespec="seconds")
            try:
                note = open(os.path.join(d, f"{ns}.note"), encoding="utf-8").read()
            except OSError:
                note = ""
            out.append((f"gz:{k}/{ns}.gz", t, note))
    return out

# ---------- noise rules ----------
def ignore_patterns(path):
    """ignore.conf lines: <path glob> :: <regex>. Lines matching the regex don't count as changes."""
    pats = []
    if os.path.exists(IGNORE_CONF):
        with open(IGNORE_CONF, encoding="utf-8") as f:
            for line in f:
                line = line.rstrip("\n")
                if not line.strip() or line.lstrip().startswith("#") or " :: " not in line:
                    continue
                glob, rx = line.split(" :: ", 1)
                glob = glob.strip()
                if fnmatch.fnmatch(norm_path(path), glob) or fnmatch.fnmatch(os.path.basename(path), glob):
                    try:
                        pats.append(re.compile(rx))
                    except re.error:
                        pass
    return pats

def normalized(text, pats):
    """Text with line endings, trailing spaces, trailing blank lines and ignored lines taken out."""
    lines = [l.rstrip() for l in text.splitlines()]
    lines = [l for l in lines if not any(p.search(l) for p in pats)]
    while lines and not lines[-1]:
        lines.pop()
    return lines

def unified(old, new, path):
    return list(difflib.unified_diff(old.splitlines(), new.splitlines(),
                                     fromfile="before/" + os.path.basename(path),
                                     tofile="after/" + os.path.basename(path), lineterm=""))

def fence(text):
    run = max((len(m) for m in re.findall(r"`+", text)), default=0)
    return "`" * max(3, run + 1)

# ---------- writing entries ----------
def write_entry(path, trigger, kind, facts, diff_lines=None, sess_id="", tool_use_id=""):
    """Append one Markdown entry to this writer's file for today. Returns (entry id, file)."""
    t = now()
    before, after = facts.get("before_sha", ""), facts.get("after_sha", "")
    eid = hashlib.sha1(f"{norm_path(path)}|{before}|{after}|{kind}".encode()).hexdigest()[:12]
    utc = t.astimezone(datetime.timezone.utc).isoformat(timespec="milliseconds")
    out = [f"<!-- fc:entry v=1 id={eid} utc={utc} writer={writer_name(sess_id)} -->",
           f"## {t:%H:%M:%S %z} · {trigger} · {kind}", "",
           f"- File: `{norm_path(path)}`"]
    if tool_use_id:
        out.append(f"- Tool call: `{tool_use_id}`")
    for label, key in (("Note", "note"), ("Before", "before"), ("After", "after"), ("Lines", "lines")):
        if facts.get(key):
            out.append(f"- {label}: {facts[key]}")
    out.append(f"- Redaction: {'on' if REDACT else 'off'}")
    if diff_lines:
        body = redact("\n".join(diff_lines))
        if len(diff_lines) > MAX_DIFF_LINES:
            side = os.path.join(os.path.dirname(day_file(path, t)), "diffs")
            os.makedirs(side, exist_ok=True)
            fn = os.path.join(side, f"{t:%Y%m%d}_{eid}.diff")
            with open(fn, "w", encoding="utf-8") as f:
                f.write(body + "\n")
            out.append(f"- Diff: {len(diff_lines)} lines, too long to inline; see `{os.path.relpath(fn, os.path.dirname(day_file(path, t)))}`")
        else:
            fc = fence(body)
            out += ["", fc + "diff", body, fc]
    dest = day_file(path, t, writer_name(sess_id))
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    fd = os.open(dest, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
    try:
        os.write(fd, ("\n".join(out) + "\n\n").encode("utf-8"))   # one write: same-machine writers never interleave
    finally:
        os.close(fd)
    return eid, dest

def describe(data, binary):
    return f"sha256 `{sha256(data)[:16]}`, {len(data)} bytes" + (", binary" if binary else "")

def notice_later(text):
    if NOTIFY_DELETES == "startup":
        append_line(NOTICES, text)

# ---------- the check ----------
def watch(path, trigger, sess_id="", tool_use_id=""):
    """Start watching path: take a baseline snapshot and log that watching began."""
    path = norm_path(path)
    if is_ours(path):
        return None
    exists, data = read_file(path)
    binary = exists and is_binary(data)
    st = {"v": 2, "path": path, "added_utc": utc_now(), "exists": exists, "sha": sha256(data) if exists else "",
          "size": len(data), "binary": binary, "ref": None, "gone": False, "stale": False}
    if exists and not binary:
        st["ref"] = store_put(path, data, f"baseline ({trigger})")
    save_state(st)
    manifest_add(log_folder(path))
    write_entry(path, trigger, "watch started",
                {"note": "first time an agent touched this file; later changes are compared with this baseline",
                 "after": describe(data, binary) if exists else "file does not exist yet",
                 "after_sha": st["sha"]}, sess_id=sess_id, tool_use_id=tool_use_id)
    return st

def _find_renamed(st):
    """Look for a file with the same content as a vanished watched file."""
    watched = {s["path"] for s in all_states() if not s.get("gone")}
    seen = 0
    roots = [os.path.dirname(st["path"])] + [norm_path(r) for r in RENAME_SCAN]
    for root in roots:
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS and not is_ours(os.path.join(dirpath, d))]
            for fn in filenames:
                seen += 1
                if seen > RENAME_SCAN_LIMIT:
                    return None
                p = norm_path(os.path.join(dirpath, fn))
                if p == st["path"] or p in watched:
                    continue
                try:
                    if os.path.getsize(p) != st["size"]:
                        continue
                except OSError:
                    continue
                ok, data = read_file(p)
                if ok and sha256(data) == st["sha"]:
                    return p
            if root == os.path.dirname(st["path"]):
                break   # the file's own folder: no need to go deeper there
    return None

def check(path, trigger, sess_id="", tool_use_id="", auto_watch=True, actor=None):
    """Compare path with its last snapshot, log any real change, and move the snapshot forward.
    A change found where the agent couldn't have made it marks the file stale for the agent. Where the
    harness tells sessions apart (actor given), an agent's own write marks it stale for every other session.
    Returns the kind of entry logged, or None."""
    path = norm_path(path)
    if is_ours(path):
        return None
    st = load_state(path)
    if st is None:
        if auto_watch:
            watch(path, trigger, sess_id, tool_use_id)
            return "watch started"
        return None
    outside = trigger in OUTSIDE
    exists, data = read_file(path)
    if not exists:
        if not st["exists"]:
            return None
        new = _find_renamed(st)
        st["exists"] = False
        if new:
            nst = dict(st, path=new, exists=True, gone=False, ref=store_copy(st.get("ref"), new, f"renamed from {path}"),
                       added_utc=utc_now())
            save_state(nst)
            manifest_add(log_folder(new))
            st["gone"], st["renamed_to"] = True, new
            save_state(st)
            write_entry(path, trigger, "renamed", {"note": f"moved to `{new}` (same content)", "before_sha": st["sha"], "after_sha": "renamed:" + new}, sess_id=sess_id, tool_use_id=tool_use_id)
            write_entry(new, trigger, "renamed", {"note": f"moved here from `{path}` (same content); watching continues", "before_sha": "renamed:" + path, "after_sha": st["sha"]}, sess_id=sess_id, tool_use_id=tool_use_id)
            if outside:
                notice_later(f"{path} was renamed to {new}")
            return "renamed"
        save_state(st)
        write_entry(path, trigger, "deleted", {"before": f"sha256 `{st['sha'][:16]}`, {st['size']} bytes", "before_sha": st["sha"], "after_sha": "deleted",
                                               "note": "the last version is kept in the snapshot store" if st.get("ref") else ""},
                    sess_id=sess_id, tool_use_id=tool_use_id)
        if outside:
            notice_later(f"{path} was deleted")
        return "deleted"
    new_sha = sha256(data)
    if st["exists"] and new_sha == st["sha"]:
        return None
    binary = is_binary(data)
    kind = "modified" if st["exists"] else ("created" if not st["sha"] else "recreated")
    facts = {"before": f"sha256 `{st['sha'][:16]}`, {st['size']} bytes" if st["sha"] else "absent",
             "after": describe(data, binary), "before_sha": st["sha"], "after_sha": new_sha}
    notes = []
    if outside:
        notes.append("changed outside the agent's tools since its last write or check, probably by the user; "
                     "the earlier version is kept in the snapshot store")
    diff = None
    if binary or st.get("binary"):
        notes.append("binary file: only the checksum and size are compared")
    else:
        old = store_get(st.get("ref")).decode("utf-8", "replace") if st["sha"] else ""
        new = data.decode("utf-8")
        if st["exists"] and normalized(old, ignore_patterns(path)) == normalized(new, ignore_patterns(path)):
            st.update(sha=new_sha, size=len(data), ref=store_put(path, data, f"noise only ({trigger})"),
                      noise=st.get("noise", 0) + 1)
            save_state(st)
            return None      # only line endings, trailing spaces or ignored lines changed
        diff = unified(old, new, path)
        plus = sum(1 for l in diff if l.startswith("+") and not l.startswith("+++"))
        minus = sum(1 for l in diff if l.startswith("-") and not l.startswith("---"))
        facts["lines"] = f"+{plus} −{minus}"
        if st.get("noise"):
            notes.append(f"{st['noise']} earlier change(s) touched only line endings, trailing spaces "
                         "or ignored lines and weren't logged, so the diff starts from the last of them "
                         "(every version is kept in the snapshot store)")
    facts["note"] = "; ".join(notes)
    st.update(exists=True, gone=False, sha=new_sha, size=len(data), binary=binary,
              ref=None if binary else store_put(path, data, f"{kind} ({trigger})"))
    st.pop("renamed_to", None)
    st["noise"] = 0
    if outside:
        st.update(stale=True, notified=False, seen_by=[], stale_by="outside")
    elif trigger == "agentwrite" and actor:
        st.update(stale=True, seen_by=[actor], stale_by="agent", notified=True)   # current only for the writer
    elif trigger == "agentwrite":
        st.update(stale=False, seen_by=[])   # the agent wrote this content itself (a shell edit doesn't show it the result)
    _, dest = write_entry(path, trigger, kind, facts, diff, sess_id=sess_id, tool_use_id=tool_use_id)
    st["last_log"] = dest
    save_state(st)
    return kind

def mark_seen(path, actor=None):
    """The agent has just read the file, so its copy is current again (for that session, when actor is given)."""
    st = load_state(path)
    if not st or not st.get("stale"):
        return
    if actor is None:
        st["stale"] = False
    elif actor not in st.setdefault("seen_by", []):
        st["seen_by"].append(actor)
    save_state(st)

def stale_for(st, actor=None):
    """True when this session's copy of the file may be out of date."""
    return bool(st and st.get("stale") and (actor is None or actor not in (st.get("seen_by") or [])))

def check_all(trigger, sess_id="", tool_use_id=""):
    results = {}
    for st in all_states():
        if st.get("gone") and not os.path.exists(st["path"]):
            continue
        try:
            k = check(st["path"], trigger, sess_id, tool_use_id, auto_watch=False)
        except Exception as e:   # one bad file must not stop the rest
            k = f"error: {e}"
        if k:
            results[st["path"]] = k
    return results

# ---------- telling the agent and the user ----------
def protocol_text():
    try:
        with open(PROTOCOL, encoding="utf-8") as f:
            t = f.read().strip()
        return t or DEFAULT_PROTOCOL
    except OSError:
        return DEFAULT_PROTOCOL

def stale_messages(path, for_shell=False):
    """(text for the agent, text for the user) about an outside change to path."""
    st = load_state(path) or {}
    user = NOTICE.format(file=os.path.basename(path))
    where = st.get("last_log", "")
    who = ("another agent session wrote to it. Its edits are preserved and the diff is logged"
           if st.get("stale_by") == "agent" else
           "the user edited it. Their edits are preserved and the diff is logged")
    agent = (f"file-changelog: {norm_path(path)} changed since you last read or wrote it, probably because {who}"
             + (f" in {where}" if where else "") + ". Your copy may be out of date. "
             + ("Check that this command works on the current version. " if for_shell else
                "Read the file again before you write it, and make your change on top of the current version. ")
             + ("" if st.get("stale_by") == "agent" else f"The user has been told: \"{user}\"\n")
             + f"The user's protocol for this:\n{protocol_text()}")
    return agent, user

def take_notice(path):
    """True the first time the user should hear about the current outside change."""
    st = load_state(path)
    if not st or st.get("notified"):
        return False
    st["notified"] = True
    save_state(st)
    return True

def words(cmd):
    return set(re.findall(r"[^\s'\"`;|&<>()=]+", cmd or ""))

def touched_by_command(cmd, cwd=""):
    """Watched files a shell command names: by full path, path from cwd, or file name."""
    w = words(cmd)
    names = {os.path.basename(x) for x in w}
    hits = []
    for st in all_states():
        if st.get("gone"):
            continue
        p = st["path"]
        rel = os.path.relpath(p, cwd) if cwd else ""
        if p in w or (rel and (rel in w or "./" + rel in w)) or os.path.basename(p) in names:
            hits.append(p)
    return hits

def log_error(msg):
    os.makedirs(STATE, exist_ok=True)
    with open(os.path.join(STATE, "errors.log"), "a", encoding="utf-8") as f:
        f.write(f"{now().isoformat(timespec='seconds')} {msg}\n")
```

`scripts/fc_hook.py`:

```python
#!/usr/bin/env python3
"""file-changelog hook. Reads one hook payload on stdin, turns it into a neutral event (harness.py, using the
agent-harness.json the agent wrote at install), and answers in the harness's own format.
before_tool  write/edit  -> prewrite for every file the call touches (a patch can touch several): log changes made
                            since the last snapshot. If one changed outside this session and it hasn't read it since,
                            stop the call (GUARD=block, where the harness can block) or warn, and tell the user once.
before_tool  shell       -> check only the watched files the command names
after_tool / tool_failed -> agentwrite for write/edit files, shellwrite for a shell command's files
after_tool   read        -> this session's copy is current again (and log any change first)
session_start            -> merge finished days, check every watched file
file_changed             -> external (a harness's live file watching, if turned on)
Exits 0 unless the harness's own deny answer needs another code: a broken hook must never stop the agent.
Errors go to FileChanges/.state/errors.log."""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fc_common as fc
import harness

def watch_paths():
    return [s["path"] for s in fc.all_states() if not s.get("gone")]

def shell_record(tuid, sid):
    return os.path.join(fc.PENDING_DIR, f"shell-{fc.slug(tuid or sid or 'x')}.json")

def touched(n):
    out = []
    for f in n.get("files", []):
        out.append(f["path"])
        if f.get("to"):
            out.append(f["to"])
    return out

def decide(n, c):
    ev, kind = n["event"], n.get("kind")
    sid, tuid = n.get("session", ""), n.get("call_id") or ""
    who = harness.actor(n, c)
    paths = touched(n)
    if ev == "before_tool" and kind in ("write", "edit") and paths:
        deny, warn, tell = [], [], []
        for path in paths:
            fc.check(path, "prewrite", sid, tuid)
            st = fc.load_state(path)
            if fc.stale_for(st, who) and fc.GUARD != "off":
                agent, user = fc.stale_messages(path)
                if fc.take_notice(path):
                    tell.append(user)
                (deny if fc.GUARD == "block" and c.get("can_block") else warn).append(agent)
        if deny:                     # the call doesn't run, so nothing is pending
            return {"action": "deny", "agent": "\n\n".join(deny + warn), "user": "\n".join(tell)}
        for path in paths:
            fc.mark_pending(path)
        if warn:
            return {"action": "notify", "agent": "\n\n".join(warn), "user": "\n".join(tell)}
    elif ev == "before_tool" and kind == "shell":
        hits = fc.touched_by_command(n.get("command", ""), n.get("cwd", ""))
        if not hits:
            return None
        os.makedirs(fc.PENDING_DIR, exist_ok=True)
        with open(shell_record(tuid, sid), "w", encoding="utf-8") as f:
            json.dump(hits, f)
        stale = []
        for p in hits:
            fc.check(p, "before shell", sid, tuid, auto_watch=False)
            fc.mark_pending(p)
            if fc.stale_for(fc.load_state(p), who):
                stale.append(p)
        if stale and fc.BASH_GUARD != "off":       # a shell command may only read, so it is never stopped
            texts = [fc.stale_messages(p, for_shell=True) for p in stale]
            tell = [u for p, (_, u) in zip(stale, texts) if fc.take_notice(p)]
            return {"action": "notify", "agent": "\n\n".join(a for a, _ in texts), "user": "\n".join(tell)}
    elif ev in ("after_tool", "tool_failed") and kind in ("write", "edit") and paths:
        for path in paths:
            fc.check(path, "agentwrite", sid, tuid, actor=who)
            if ev == "after_tool":
                fc.mark_seen(path, who)       # the session's copy is what it just wrote
            fc.clear_pending(path)
    elif ev in ("after_tool", "tool_failed") and kind == "shell":
        rec = shell_record(tuid, sid)
        try:
            with open(rec, encoding="utf-8") as f:
                hits = json.load(f)
            os.remove(rec)
        except (OSError, ValueError):
            return None
        for p in hits:
            fc.check(p, "shellwrite", sid, tuid, auto_watch=False, actor=who)
            fc.clear_pending(p)
    elif ev == "after_tool" and kind == "read" and paths:
        for path in paths:
            if fc.load_state(path) is not None:
                fc.check(path, "read", sid, tuid, auto_watch=False)
                fc.mark_seen(path, who)
            elif fc.WATCH_ON_READ:
                fc.watch(path, "read", sid, tuid)
    elif ev == "session_start":
        import fc_merge
        fc_merge.merge()
        fc.check_all("sessionstart", sid)
        if fc.cfg("FILECHANGELOG_LIVE_WATCH", "0") == "1":
            return {"action": "none", "watch_paths": watch_paths()}
    elif ev == "file_changed":
        for fp in paths:
            if not fc.is_pending(fp):          # an agent write in progress is logged by its own hook
                fc.check(fp, "external", sid, auto_watch=False)
        return {"action": "none", "watch_paths": watch_paths()}
    return None

def main():
    code = 0
    try:
        h = harness.load(fc.SETTINGS_DIR)
        raw = harness.read_payload(sys.stdin.read(), h)
        n = harness.to_neutral(raw, h, fc.SETTINGS_DIR)
        if not n:
            harness.note_unmapped(fc.STATE, raw, h)
            return 0
        d = decide(n, harness.caps(h))
        if d:
            code = harness.emit(harness.reply(d, h, n, fc.SETTINGS_DIR))
    except Exception as e:
        try:
            fc.log_error(f"hook: {type(e).__name__}: {e}")
        except Exception:
            pass
        return 0
    return code

if __name__ == "__main__":
    sys.exit(main())
```

`scripts/fc_install.py`:

```python
#!/usr/bin/env python3
"""file-changelog install helper. Every check is scripted, so the agent only spends words when
something needs the user's answer.
fc_install.py check        prints only what isn't ready: MISSING: (dependencies), ASK: (a question for the
                           user, with its setting), INHERIT: (a setting taken from another skill; mention it),
                           TODO: (a step the agent takes, some with the user's yes). Prints nothing when ready.
                           Exit 0 = ready, 10 = something to ask or do, 11 = a required dependency is missing.
fc_install.py init         create the folders and files, fill .env with defaults for unset settings,
                           add the index line, the start item and the backup batch (each once)
fc_install.py set KEY=VALUE [...]   change settings in .env (keeps comments and other lines)
fc_install.py hook-json    the Claude Code hooks block to add to settings.json (only with the user's yes)"""
import json, os, re, shutil, subprocess, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fc_common as fc
import harness                    # neutral hook events (same file in every skill)

SKILL = "file-changelog"
DEFAULTS = [  # key, default, comment; written to .env at init for keys that aren't set yet
    ("FILECHANGELOG_REDACT", "1", "1 = take secrets out of diffs (default), 0 = keep diffs exactly as written"),
    ("FILECHANGELOG_NOTIFY_DELETES", "startup", "startup = tell the user at the next session start; silent = only log"),
    ("FILECHANGELOG_GUARD", "block", "block | warn | off: what happens when the agent writes over edits it hasn't read"),
    ("FILECHANGELOG_BASH_GUARD", "warn", "warn | off: tell the agent when a shell command names a file changed outside it"),
    ("FILECHANGELOG_LOCATION", "beside", "beside = changelogs in a FileChanges folder next to each file; central = all in <home>/FileChanges"),
    ("FILECHANGELOG_STORE", "auto", "auto | git | gzip (auto uses git when it is installed)"),
    ("FILECHANGELOG_WATCH_ON_READ", "0", "1 = start watching files the agent only reads"),
    ("FILECHANGELOG_NOTIFY_ON_START", "0", "1 = at session start, tell the user how many watched files changed"),
    ("FILECHANGELOG_CONTEXT_ON_START", "0", "1 = at session start, tell the agent which files changed outside it (costs tokens)"),
    ("FILECHANGELOG_AGENT", "ClaudeCode", "agent product name, no spaces or dashes"),
    ("FILECHANGELOG_TZ", "", "IANA time zone for entry times; empty = the machine's"),
]
ASKED = {  # settings the user chooses; the agent asks only when they are unset
    "FILECHANGELOG_REDACT": "Should diffs in your changelogs have secrets (keys, tokens, passwords) taken out? "
                            "yes = 1 (recommended), no = 0",
    "FILECHANGELOG_NOTIFY_DELETES": "When a watched file is deleted or renamed, should I tell you at the next "
                                    "session start, or only log it quietly? startup or silent",
}

def env_values():
    vals = {}
    if os.path.exists(fc.ENV_FILE):
        for line in open(fc.ENV_FILE, encoding="utf-8"):
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                v = v.strip()
                if len(v) >= 2 and v[0] == v[-1] and v[0] in "'\"":   # one pair of surrounding quotes
                    v = v[1:-1]
                vals[k.strip()] = v
    return vals

def set_values(pairs):
    lines = open(fc.ENV_FILE, encoding="utf-8").read().splitlines() if os.path.exists(fc.ENV_FILE) else []
    for k, v in pairs.items():
        hit = False
        for i, l in enumerate(lines):
            if re.match(rf"^\s*{re.escape(k)}\s*=", l):
                lines[i], hit = f"{k}={v}", True
        if not hit:
            lines.append(f"{k}={v}")
    os.makedirs(os.path.dirname(fc.ENV_FILE), exist_ok=True)
    tmp = fc.ENV_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    os.replace(tmp, fc.ENV_FILE)

def other_redact():
    """Tool-log's redaction choice, if the user already made one."""
    if "TOOLLOG_REDACT" in os.environ:
        return os.environ["TOOLLOG_REDACT"]
    p = os.path.join(fc.SETTINGS_DIR, "tool-log", ".env")
    if os.path.exists(p):
        for line in open(p, encoding="utf-8"):
            if line.strip().startswith("TOOLLOG_REDACT="):
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    return None

def hooks_installed():
    proj = os.environ.get("CLAUDE_PROJECT_DIR", os.getcwd())
    for sf in (os.path.expanduser("~/.claude/settings.json"), os.path.join(proj, ".claude", "settings.json"),
               os.path.join(proj, ".claude", "settings.local.json")):
        try:
            if "fc_hook.py" in open(sf, encoding="utf-8").read():
                return True
        except OSError:
            pass
    return False

def startup_tool():
    p = os.path.join(fc.SETTINGS_DIR, "session-startup", "scripts", "startup_install.py")
    return p if os.path.exists(p) else None

def start_item_registered():
    d = os.path.join(fc.SETTINGS_DIR, "session-startup", "startup.d")
    return os.path.isdir(d) and any(n.endswith("-" + SKILL + ".sh") for n in os.listdir(d))

def backup_tool():
    p = os.path.join(fc.SETTINGS_DIR, "scheduled-backups", "scripts", "backup_admin.py")
    return p if os.path.exists(p) else None

def harness_lines(settings_dir):
    """The harness description's install lines, and whether this harness has hooks at all."""
    lines = harness.status(settings_dir)
    return lines, bool(harness.caps(harness.load(settings_dir)).get("hooks", True))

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
    if not fc._git_ok():
        out.append(f"MISSING: git (optional: without it only the last {fc.GZIP_KEEP} versions of each file are "
                   "kept, as gzip copies, instead of the full history)")
    vals = env_values()
    for key, q in ASKED.items():
        if key in vals or key in os.environ:
            continue
        if key == "FILECHANGELOG_REDACT" and other_redact() in ("0", "1"):
            out.append(f"INHERIT: FILECHANGELOG_REDACT={other_redact()} (same as your tool-log setting)")
            continue
        out.append(f"ASK: {key}: {q}"); code = code or 10
    if not os.path.exists(fc.ENV_FILE) or not os.path.exists(fc.MANIFEST):
        out.append("TODO: run fc_install.py init"); code = code or 10
    hl, has_hooks = harness_lines(fc.SETTINGS_DIR)
    for l in hl:
        out.append(l); code = code or 10
    if has_hooks and not hooks_installed():
        out.append("TODO: hooks not in settings.json: show the user fc_install.py hook-json and add it only with their yes "
                   "(agents without hooks call fc_check.py --before/--after/--read instead)"); code = code or 10
    if startup_tool() and not start_item_registered():
        out.append("TODO: start item not registered with session-startup (init does it)"); code = code or 10
    for line in out:
        print(line)
    return code

def index_line(text):
    idx = os.path.join(fc.SETTINGS_DIR, "INDEX.md")
    try:
        fd = os.open(idx, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
        os.write(fd, b"# Agent settings index\n\nOne line per skill, added when it is installed (append-only, newest last).\n"
                     b"Each line: date, skill, what it does, where its settings and data are, its start item and\n"
                     b"backup batch, and how to turn it off.\n\n")
        os.close(fd)
    except FileExistsError:
        pass
    fc.append_line(idx, text)

def init():
    for d in (fc.SKILL_DIR, fc.STATE, fc.ROOT):
        os.makedirs(d, exist_ok=True)
    vals = env_values()
    inherit = other_redact()
    missing = [(k, v, c) for k, v, c in DEFAULTS if k not in vals
               and (k not in ASKED or (k == "FILECHANGELOG_REDACT" and inherit in ("0", "1")))]  # questions stay for check
    if missing:
        with open(fc.ENV_FILE, "a", encoding="utf-8") as f:
            if not vals:
                f.write("# file-changelog settings. Environment variables with the same names override these.\n")
            for k, v, c in missing:
                if k == "FILECHANGELOG_REDACT" and inherit in ("0", "1"):
                    v = inherit
                f.write(f"# {c}\n{k}={v}\n")
    if not os.path.exists(fc.PROTOCOL):
        with open(fc.PROTOCOL, "w", encoding="utf-8") as f:
            f.write("<!-- What the agent should do when a file it is about to write was changed outside it "
                    "(usually by you). Replace the text below with your own. -->\n" + fc.DEFAULT_PROTOCOL + "\n")
    if not os.path.exists(fc.IGNORE_CONF):
        with open(fc.IGNORE_CONF, "w", encoding="utf-8") as f:
            f.write("# Lines that change on their own (a date that rolls over, a build stamp) and shouldn't count as edits.\n"
                    "# One rule per line:  <file glob> :: <regex matching the whole noisy line>\n"
                    "# Example:  *.md :: ^Last updated: \\d{4}-\\d{2}-\\d{2}$\n")
    done = []
    if not os.path.exists(fc.MANIFEST):
        fc.append_line(fc.MANIFEST, "# file-changelog MANIFEST: folders to back up, one per line (append-only; duplicates are fine)")
        fc.append_line(fc.MANIFEST, "raw: " + fc.STATE)   # full copies of your files: only in unredacted backups
        done.append("MANIFEST started")
    marker = os.path.join(fc.SKILL_DIR, ".installed")
    if not os.path.exists(marker):
        item = "session-startup/startup.d/40-file-changelog.sh" if startup_tool() else "none"
        batch = "scheduled-backups/batches/file-changelog" if backup_tool() else "none yet"
        index_line(f"- {fc.now():%Y-%m-%d} · file-changelog · logs changes to watched text files and stops agent writes "
                   f"over edits it hasn't seen · settings {fc.SKILL_DIR} (.env, protocol.md, ignore.conf, MANIFEST) · "
                   f"data {fc.ROOT}, plus FileChanges folders beside watched files (listed in MANIFEST) · start item {item} · "
                   f"backup batch {batch} · off: remove fc_hook.py from settings.json, or FILECHANGELOG_GUARD=off")
        open(marker, "w").write(fc.utc_now() + "\n")
        done.append("index line added")
    st = startup_tool()
    if st and not start_item_registered():
        where = subprocess.run([sys.executable, "-I", st, "route", SKILL], capture_output=True, text=True).stdout.strip()
        if where in ("session-startup", ""):
            tmp = os.path.join(fc.STATE, "40-file-changelog.sh")
            src = open(os.path.join(fc.HERE, "fc_startup_item.sh"), encoding="utf-8").read()
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(src.replace("__FC_SCRIPTS__", fc.HERE))
            r = subprocess.run([sys.executable, "-I", st, "register", tmp, "40-file-changelog.sh"], capture_output=True, text=True)
            os.remove(tmp)
            done.append(r.stdout.strip() or r.stderr.strip())
        else:
            print(f"ASK: START_ITEM: session-startup's routing says ask (or names {where}): where should "
                  "file-changelog's start-up check run?")
    bt = backup_tool()
    if bt and not os.path.isdir(os.path.join(fc.SETTINGS_DIR, "scheduled-backups", "batches", SKILL)):
        r = subprocess.run([sys.executable, "-I", bt, "new-batch", SKILL, "--manifest", fc.MANIFEST,
                            "--note", "file-changelog's changelog folders and snapshot store"], capture_output=True, text=True)
        done.append(r.stdout.strip() or r.stderr.strip())
    for d in done:
        print(d)
    return 0

def hook_json():
    h = f"python3 -I {os.path.join(fc.HERE, 'fc_hook.py')}"
    if other_harness(fc.SETTINGS_DIR, h, ["before_tool: write, edit and shell tools", "after_tool: write, edit, shell and read tools",
                                          "tool_failed: write, edit and shell tools (if the harness has it)"]
                     + ([] if startup_tool() else ["session_start"])):
        return 0
    cmd = [{"type": "command", "command": h, "timeout": 30}]
    blk = {"PreToolUse": [{"matcher": "Write|Edit|MultiEdit|NotebookEdit|Bash", "hooks": cmd}],
           "PostToolUse": [{"matcher": "Write|Edit|MultiEdit|NotebookEdit|Bash|Read", "hooks": cmd}],
           "PostToolUseFailure": [{"matcher": "Write|Edit|MultiEdit|NotebookEdit|Bash", "hooks": cmd}]}
    if not startup_tool():
        blk["SessionStart"] = [{"hooks": cmd}]
    print(json.dumps({"hooks": blk}, indent=2))
    return 0

def main():
    a = sys.argv[1:]
    if a[:1] == ["check"]:
        return check()
    if a[:1] == ["init"]:
        return init()
    if a[:1] == ["set"] and len(a) > 1:
        set_values(dict(x.split("=", 1) for x in a[1:] if "=" in x)); print("saved in " + fc.ENV_FILE); return 0
    if a[:1] == ["hook-json"]:
        return hook_json()
    print(__doc__); return 2

if __name__ == "__main__":
    sys.exit(main())
```

`scripts/fc_merge.py`:

```python
#!/usr/bin/env python3
"""Merge each finished day's per-writer changelog files into one file per day, sorted by time,
dropping entries two writers both logged (same entry id). Entries are copied unchanged.
Idempotent; never touches today's files unless --include-today (then nothing is removed)."""
import glob, os, re, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fc_common as fc

HEAD = re.compile(r"^<!-- fc:entry v=\d+ id=(\w+) utc=(\S+) writer=\S+ -->$", re.M)

def entries(text):
    starts = [m.start() for m in HEAD.finditer(text)]
    for i, s in enumerate(starts):
        chunk = text[s: starts[i + 1] if i + 1 < len(starts) else len(text)].rstrip("\n") + "\n\n"
        m = HEAD.match(chunk)
        yield m.group(1), m.group(2), chunk

def merge(include_today=False):
    today = f"{fc.now():%Y%m%d}"
    shard = re.compile(r"^(\d{8})_(.+)\.w-([\w\-]+)\.md$")   # this writer's file: <day>_<name>.w-<writer>.md
    groups = {}
    folders = set(glob.glob(os.path.join(fc.ROOT, "*"))) | {fc.log_folder(s["path"]) for s in fc.all_states()}
    files = [f for d in sorted(folders) if os.path.isdir(d) and os.path.abspath(d) != fc.STATE
             for f in glob.glob(os.path.join(d, "*", "*.md"))]
    for path in files:
        m = shard.match(os.path.basename(path))
        if m and (m.group(1) < today or include_today):
            groups.setdefault((os.path.dirname(path), m.group(1), m.group(2)), []).append(path)
    done = []
    for (month, day, name), shards in sorted(groups.items()):
        merged = os.path.join(month, f"{day}_{name}.md")
        seen, rows = set(), []
        srcs = ([merged] if os.path.exists(merged) else []) + sorted(shards)
        for p in srcs:
            with open(p, encoding="utf-8") as f:
                for eid, utc, chunk in entries(f.read()):
                    if eid not in seen:
                        seen.add(eid); rows.append((utc, chunk))
        rows.sort(key=lambda r: r[0])
        title = f"# Changes to {name} on {day[:4]}-{day[4:6]}-{day[6:]}\n\n"
        tmp = merged + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(title + "".join(c for _, c in rows))
        os.replace(tmp, merged)
        if day < today:
            for s in shards:
                os.remove(s)
        done.append(f"{merged}: {len(rows)} entries from {len(shards)} file(s)")
    return done

if __name__ == "__main__":
    for line in merge("--include-today" in sys.argv):
        print(line)
```

`scripts/fc_start.py`:

```python
#!/usr/bin/env python3
"""file-changelog's start-up step: merge finished days, check every watched file, and report.
Run by session-startup (through its startup.d item) or by any other start-up runner, or by hand.
Prints one summary line, then only lines a runner acts on:
  NOTIFY: <text>     for the user: queued deletes/renames (NOTIFY_DELETES=startup),
                     and changes found now (NOTIFY_ON_START=1)
  CONTEXT: <text>    for the agent: files changed outside it since last time (CONTEXT_ON_START=1)
  WATCHPATH: <path>  for Claude Code's live file watching (LIVE_WATCH=1)
Exit 0 = fine, 2 = errors (see FileChanges/.state/errors.log)."""
import os, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fc_common as fc
import fc_merge

MAX_LINES = 10
errors = 0
try:
    fc_merge.merge()
except Exception as e:
    fc.log_error(f"start merge: {e}"); errors += 1
res = fc.check_all("sessionstart")
for p, k in res.items():
    if k.startswith("error"):
        fc.log_error(f"start check {p}: {k}"); errors += 1
counts = {}
for k in res.values():
    counts[k.split(":")[0]] = counts.get(k.split(":")[0], 0) + 1
summary = ", ".join(f"{n} {k}" for k, n in sorted(counts.items())) or "no changes"
print("file-changelog: " + summary)

if fc.NOTIFY_DELETES == "startup" and os.path.exists(fc.NOTICES):
    taken = fc.NOTICES + f".taking{os.getpid()}"
    try:
        os.replace(fc.NOTICES, taken)          # take the queue; new notices start a fresh file
        lines = [l.strip() for l in open(taken, encoding="utf-8") if l.strip()]
        os.remove(taken)
    except OSError:
        lines = []
    for l in lines[:MAX_LINES]:
        print("NOTIFY: " + l + " (logged in its changelog)")
    if len(lines) > MAX_LINES:
        print(f"NOTIFY: and {len(lines) - MAX_LINES} more deletes or renames, all in their changelogs")
if fc.cfg("FILECHANGELOG_NOTIFY_ON_START", "0") == "1" and res:
    print(f"NOTIFY: {summary} in watched files since the last check")
if fc.cfg("FILECHANGELOG_CONTEXT_ON_START", "0") == "1":
    stale = [s["path"] for s in fc.all_states() if s.get("stale") and not s.get("gone")]
    if stale:
        shown = ", ".join(stale[:MAX_LINES]) + (f" and {len(stale) - MAX_LINES} more" if len(stale) > MAX_LINES else "")
        print(f"CONTEXT: file-changelog: these files changed outside you since you last read them; "
              f"read them again before editing: {shown}")
if fc.cfg("FILECHANGELOG_LIVE_WATCH", "0") == "1":
    for s in fc.all_states():
        if not s.get("gone"):
            print("WATCHPATH: " + s["path"])
sys.exit(2 if errors else 0)
```

`scripts/fc_startup_item.sh`:

```bash
#!/bin/bash
# timeout: 60
# file-changelog's item for session-startup's startup.d (or any runner that reads NOTIFY:/CONTEXT: lines).
# At install, __FC_SCRIPTS__ is replaced with the absolute path of AgentSettings/file-changelog/scripts.
exec python3 -I "__FC_SCRIPTS__/fc_start.py"
```

`scripts/fc_watch.py`:

```python
#!/usr/bin/env python3
"""Manage the watch list and noise rules.
fc_watch.py add <path> [...]        start watching now (takes a baseline)
fc_watch.py remove <path> [...]     stop watching; the changelogs stay
fc_watch.py list                    watched files, one per line
fc_watch.py ignore '<glob>' '<regex>'  lines matching regex in files matching glob don't count as changes
fc_watch.py history <path>          saved versions, newest first (0 = the current snapshot)
fc_watch.py show <path> <n>         print saved version n, for comparing or reverting (the agent writes it
                                    back with its own tool, on the user's word, so the revert is logged too)"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fc_common as fc

cmd, rest = (sys.argv[1], sys.argv[2:]) if len(sys.argv) > 1 else ("list", [])
if cmd == "add":
    for p in rest:
        print(("already watched: " if fc.load_state(p) else "watching: ") + fc.norm_path(p))
        if not fc.load_state(p):
            fc.watch(p, "manual")
elif cmd == "remove":
    for p in rest:
        try:
            os.remove(fc.state_path(p)); print("stopped: " + fc.norm_path(p))
        except FileNotFoundError:
            print("not watched: " + fc.norm_path(p))
elif cmd == "list":
    for s in fc.all_states():
        flag = " (renamed to " + s["renamed_to"] + ")" if s.get("renamed_to") else (" (deleted)" if not s["exists"] else "")
        print(s["path"] + flag)
elif cmd == "ignore" and len(rest) == 2:
    fc.append_line(fc.IGNORE_CONF, f"{rest[0]} :: {rest[1]}")
    print("added")
elif cmd == "history" and len(rest) == 1:
    for i, (ref, t, note) in enumerate(fc.history(rest[0])):
        print(f"{i}  {t}  {note}")
elif cmd == "show" and len(rest) == 2:
    h = fc.history(rest[0])
    i = int(rest[1])
    if not 0 <= i < len(h):
        print(f"no version {i}; there are {len(h)}", file=sys.stderr); sys.exit(1)
    sys.stdout.buffer.write(fc.store_get(h[i][0]))
else:
    print(__doc__); sys.exit(2)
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
