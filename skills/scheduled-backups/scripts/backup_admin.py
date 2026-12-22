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
