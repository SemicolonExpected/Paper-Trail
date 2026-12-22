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
