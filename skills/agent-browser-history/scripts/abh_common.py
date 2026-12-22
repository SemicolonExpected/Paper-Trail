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
