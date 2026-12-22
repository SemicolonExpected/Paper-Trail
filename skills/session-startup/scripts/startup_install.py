#!/usr/bin/env python3
"""session-startup install helper.
startup_install.py detect                 report start-up aggregators that already exist (JSON)
startup_install.py set-default <skill>    set defaultStartAggregationSkill in agent-startup.env
startup_install.py get-default            print it (empty if unset)
startup_install.py register <file> <NN-name>   copy a start item into startup.d (owner-only permissions)
startup_install.py unregister <NN-name> [--disable]   remove it (or keep it, renamed .disabled)
startup_install.py route <skill-name>     which aggregator a skill's start item goes to: a name, or "ask"
startup_install.py hook-json              the Claude Code SessionStart hook block for this install
startup_install.py check                  prints only what isn't ready: MISSING:, ASK: (with the choices), TODO:.
                                          Nothing printed = ready. Exit 0 = ready, 10 = something to ask or do
startup_install.py init                   create startup.d and .env (defaults for unset settings), add the index line"""
import fnmatch, glob, json, os, re, shutil, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import harness                    # neutral hook events (same file in every skill)

def load_env():
    path = os.environ.get("STARTUP_ENV") or os.path.join(os.path.dirname(HERE), ".env")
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
    vals.update({k: v for k, v in os.environ.items() if k.startswith("STARTUP_") or k in ("AGENT_SETTINGS_DIR", "AGENT_HOME")})
    return vals

CFG = load_env()
ROOT = os.path.abspath(CFG.get("STARTUP_DIR", os.path.dirname(HERE)))
ITEMS = os.path.join(ROOT, "startup.d")
SETTINGS_DIR = os.path.abspath(CFG.get("AGENT_SETTINGS_DIR", os.path.dirname(ROOT)))   # AgentSettings
ENV_FILE = os.environ.get("STARTUP_ENV") or os.path.join(os.path.dirname(HERE), ".env")
SHARED_ENV = os.path.abspath(CFG.get("STARTUP_SHARED_ENV", os.path.join(SETTINGS_DIR, "agent-startup.env")))
SKILL = "session-startup"
DEFAULTS = [
    ("STARTUP_LOG_LEVEL", "warn", "off | warn | all: what goes in Logs/StartUp (warn = errors and warnings only)"),
    ("STARTUP_NOTIFY", "errors", "errors | warn | off: what the user is told about at session start"),
    ("STARTUP_TIMEOUT", "20", "seconds each start item may run (an item can set its own with a '# timeout: N' line)"),
    ("STARTUP_PARALLEL", "8", "how many start items may run at the same time (each is its own process either way)"),
    ("STARTUP_ROUTING", "ask_if_unsure", "always_ask | rules | ask_if_unsure: where other skills' start items go"),
    ("STARTUP_AGENT", "ClaudeCode", "agent product name for the log file name, no spaces or dashes"),
    ("STARTUP_TZ", "", "IANA time zone for log times; empty = the machine's"),
]
KEY = "defaultStartAggregationSkill"
START_WORDS = re.compile(r"(?i)(session ?start|on (session )?(start|resume)|at start-?up|start-?up|when (a|the|each|every) (new )?session (starts|begins|resumes)|start of (each|every) session)")

def get_default():
    if os.path.exists(SHARED_ENV):
        with open(SHARED_ENV, encoding="utf-8") as f:
            for line in f:
                if line.strip().startswith(KEY + "="):
                    return line.split("=", 1)[1].strip().strip('"').strip("'")
    return ""

def set_default(name):
    lines = open(SHARED_ENV, encoding="utf-8").read().splitlines() if os.path.exists(SHARED_ENV) else [
        "# Shared by the user's agent skills. Read by any skill with a start-up step."]
    lines = [l for l in lines if not l.strip().startswith(KEY + "=")] + [f"{KEY}={name}"]
    os.makedirs(os.path.dirname(SHARED_ENV), exist_ok=True)
    tmp = SHARED_ENV + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    os.replace(tmp, SHARED_ENV)

def settings_files():
    proj = os.environ.get("CLAUDE_PROJECT_DIR", os.getcwd())
    return [os.path.expanduser("~/.claude/settings.json"), os.path.join(proj, ".claude", "settings.json"),
            os.path.join(proj, ".claude", "settings.local.json")]

def detect():
    found = {"defaultStartAggregationSkill": get_default(), "shared_env": SHARED_ENV,
             "session_start_hooks": [], "instruction_lines": [], "other_startup_folders": [], "cron_reboot": []}
    me = os.path.join(HERE, "startup_run.py")
    for sf in settings_files():
        try:
            data = json.load(open(sf, encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for group in (data.get("hooks", {}) or {}).get("SessionStart", []) or []:
            for h in group.get("hooks", []):
                cmd = h.get("command", "") or h.get("tool", "")
                found["session_start_hooks"].append({"file": sf, "matcher": group.get("matcher", ""),
                                                     "command": cmd, "ours": "startup_run.py" in cmd and me in cmd})
    proj = os.environ.get("CLAUDE_PROJECT_DIR", os.getcwd())
    for doc in [os.path.expanduser("~/.claude/CLAUDE.md"), os.path.join(proj, "CLAUDE.md"),
                os.path.join(proj, ".claude", "CLAUDE.md"), os.path.join(proj, "AGENTS.md")]:
        try:
            for i, line in enumerate(open(doc, encoding="utf-8", errors="replace"), 1):
                if START_WORDS.search(line):
                    found["instruction_lines"].append({"file": doc, "line": i, "text": line.strip()[:200]})
        except OSError:
            pass
    shared = os.path.dirname(ROOT)
    for d in glob.glob(os.path.join(shared, "**", "startup.d"), recursive=True):
        if os.path.abspath(d) != ITEMS:
            found["other_startup_folders"].append(d)
    try:
        cron = subprocess.run(["crontab", "-l"], capture_output=True, text=True, timeout=5).stdout
        found["cron_reboot"] = [l for l in cron.splitlines() if l.strip().startswith("@reboot")]
    except (OSError, subprocess.SubprocessError):
        pass
    found["other_aggregator_found"] = bool(
        [h for h in found["session_start_hooks"] if not h["ours"]] or found["instruction_lines"]
        or found["other_startup_folders"] or found["cron_reboot"]
        or (found["defaultStartAggregationSkill"] not in ("", "session-startup")))
    return found

def route(skill):
    mode = CFG.get("STARTUP_ROUTING", "ask_if_unsure").lower()
    default = get_default()
    if mode == "always_ask":
        return "ask"
    conf = os.path.join(ROOT, "routing.conf")
    if os.path.exists(conf):
        for line in open(conf, encoding="utf-8"):
            line = line.split("#", 1)[0].strip()
            if "=" in line:
                pat, target = (x.strip() for x in line.split("=", 1))
                if fnmatch.fnmatch(skill, pat):
                    return target
    if mode == "rules" and default:
        return default
    if mode == "ask_if_unsure" and default and not detect()["other_aggregator_found"]:
        return default               # only one aggregator: nothing to be unsure about
    return "ask"

def hooks_installed():
    me = os.path.join(HERE, "startup_run.py")
    for sf in settings_files():
        try:
            if me in open(sf, encoding="utf-8").read():
                return True
        except OSError:
            pass
    return False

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
    d = detect()
    default = d["defaultStartAggregationSkill"]
    if default == "":
        if d["other_aggregator_found"]:
            found = []
            found += [f"SessionStart hook: {h['command']}" for h in d["session_start_hooks"] if not h["ours"]]
            found += [f"{os.path.basename(x['file'])} line {x['line']}: {x['text']}" for x in d["instruction_lines"]]
            found += [f"start-up folder: {x}" for x in d["other_startup_folders"]]
            found += [f"cron: {x}" for x in d["cron_reboot"]]
            out.append("ASK: START_AGGREGATOR: You already have start-up steps (" + "; ".join(found[:5])
                       + (f"; and {len(found) - 5} more" if len(found) > 5 else "")
                       + "). Should session-startup replace that, run alongside it with rules for which start items "
                       "go where, or not be installed? replace | alongside | skip"); code = code or 10
        else:
            out.append("TODO: no other start-up aggregator found: run set-default session-startup"); code = code or 10
    elif default != SKILL:
        out.append(f"NOTE: defaultStartAggregationSkill is {default}; session-startup runs alongside it "
                   "(see STARTUP_ROUTING and routing.conf)")
    if not os.path.exists(ENV_FILE):
        out.append("TODO: run startup_install.py init"); code = code or 10
    hl, has_hooks = harness_lines(SETTINGS_DIR)
    for l in hl:
        out.append(l); code = code or 10
    if default in ("", SKILL) and has_hooks and not hooks_installed():
        out.append("TODO: SessionStart hook not in settings.json: show the user hook-json and add it only with "
                   "their yes (agents without hooks run startup_run.py at the start of each session)"); code = code or 10
    for line in out:
        print(line)
    return code

def index_line(text):
    idx = os.path.join(SETTINGS_DIR, "INDEX.md")
    try:
        fd = os.open(idx, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
        os.write(fd, b"# Agent settings index\n\nOne line per skill, added when it is installed (append-only, newest last).\n"
                     b"Each line: date, skill, what it does, where its settings and data are, its start item and\n"
                     b"backup batch, and how to turn it off.\n\n")
        os.close(fd)
    except FileExistsError:
        pass
    fd = os.open(idx, os.O_WRONLY | os.O_APPEND, 0o644)
    try:
        os.write(fd, (text + "\n").encode("utf-8"))
    finally:
        os.close(fd)

def init():
    os.makedirs(ITEMS, exist_ok=True)
    vals = load_env() if os.path.exists(ENV_FILE) else {}
    missing = [(k, v, c) for k, v, c in DEFAULTS if k not in vals]
    if missing:
        with open(ENV_FILE, "a", encoding="utf-8") as f:
            if f.tell() == 0:
                f.write("# session-startup settings. Environment variables with the same names override these.\n")
            for k, v, c in missing:
                f.write(f"# {c}\n{k}={v}\n")
    if not os.path.exists(os.path.join(ROOT, "routing.conf")):
        with open(os.path.join(ROOT, "routing.conf"), "w", encoding="utf-8") as f:
            f.write("# Which start-up aggregator each skill's start item goes to (used when STARTUP_ROUTING is rules\n"
                    "# or ask_if_unsure). One rule per line: <skill name glob> = <aggregator name>\n"
                    "# Example:  file-changelog = session-startup\n")
    marker = os.path.join(ROOT, ".installed")
    if not os.path.exists(marker):
        log_dir = CFG.get("STARTUP_LOG_DIR", os.path.join(os.path.dirname(SETTINGS_DIR), "Logs", "StartUp"))
        index_line(f"- {time.strftime('%Y-%m-%d')} · session-startup · runs every start item in startup.d at session "
                   f"start, in order, each with a time limit, and tells you only about problems · settings {ROOT} "
                   f"(.env, routing.conf, startup.d/) · default aggregator in {SHARED_ENV} · logs {log_dir} · "
                   "off: remove startup_run.py from settings.json; turn one item off by renaming it to end in .disabled")
        open(marker, "w").write(time.strftime("%Y-%m-%dT%H:%M:%S%z") + "\n")
        print("index line added")
    print("ready: " + ITEMS)
    return 0

def main():
    a = sys.argv[1:]
    cmd = a[0] if a else ""
    if cmd == "check":
        return check()
    if cmd == "init":
        return init()
    if cmd == "detect":
        print(json.dumps(detect(), indent=1))
    elif cmd == "get-default":
        print(get_default())
    elif cmd == "set-default" and len(a) == 2:
        set_default(a[1]); print(f"{KEY}={a[1]} in {SHARED_ENV}")
    elif cmd == "register" and len(a) == 3:
        if not re.match(r"^\d{2,3}-[\w.\-]+$", a[2]):
            print("name must look like 30-file-changelog.sh"); return 2
        os.makedirs(ITEMS, exist_ok=True)
        dest = os.path.join(ITEMS, a[2])
        shutil.copyfile(a[1], dest)
        os.chmod(dest, 0o700)
        print("registered " + dest)
    elif cmd == "unregister" and len(a) >= 2:
        p = os.path.join(ITEMS, a[1])
        if not os.path.exists(p):
            print("not registered: " + a[1]); return 1
        if "--disable" in a:
            os.replace(p, p + ".disabled"); print("disabled " + p)
        else:
            os.remove(p); print("removed " + p)
    elif cmd == "route" and len(a) == 2:
        print(route(a[1]))
    elif cmd == "hook-json":
        run = os.path.join(HERE, "startup_run.py")
        if other_harness(SETTINGS_DIR, f"python3 -I {run} --hook", ["session_start (allow it up to 300 seconds)"]):
            return 0
        print(json.dumps({"hooks": {"SessionStart": [{"hooks": [
            {"type": "command", "command": f"python3 -I {run} --hook", "timeout": 300}]}]}}, indent=2))
    else:
        print(__doc__); return 2
    return 0

if __name__ == "__main__":
    sys.exit(main())
