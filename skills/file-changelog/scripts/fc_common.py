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
