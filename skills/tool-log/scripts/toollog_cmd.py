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
