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
