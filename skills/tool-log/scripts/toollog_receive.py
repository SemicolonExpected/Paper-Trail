#!/usr/bin/env python3
"""Store log files a thread handed off, in this (parent) agent's Logs/threads/<thread uid>/.
Usage: toollog_receive.py <thread uid> [<file or folder> ...]
With only a uid, it makes the thread's folder (for a thread that will log straight into it) and nothing else.
Takes the thread's .jsonl day files and its outputs/*.txt side files. A folder (the thread's Logs) keeps its layout
under threads/<uid>/, including the thread's own threads/ folder if it has one; a loose file goes to
threads/<uid>/YYYY-MM/ (or YYYY-MM/outputs/), the layout of the thread's own Logs, so side-file paths still work. A file received again replaces the stored one only when it is
the same file grown (logs are append only); anything else is refused and left as it was.
Writes threads/README.md if it isn't there."""
import os, re, shutil, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from toollog_common import LOG_DIR, wants_help

README = """# Thread logs

Each folder here holds the tool-call log files of one thread (an agent that this agent started and that hands
its work back to it). A thread hands its files over each night, or before it ends, whichever comes first.

The folders are named by each thread's uid, not its title, because thread titles read like sentences or
snippets and don't make usable folder names.

A thread keeps its own threads' folders inside its own folder (in its own threads/), so these folders form a
family tree of the agents that use tools.
"""

DAY = re.compile(r"^(\d{4})(\d{2})\d{2}_")

def main():
    if len(sys.argv) < 2 or wants_help(sys.argv[1:]):
        print(__doc__); return 0 if len(sys.argv) > 1 else 2
    uid, sources = sys.argv[1], sys.argv[2:]
    if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.\-]*", uid):
        print(f"ERROR: {uid!r} isn't a usable uid (letters, digits, _ . - only)"); return 2
    threads = os.path.join(LOG_DIR, "threads")
    os.makedirs(threads, exist_ok=True)
    if not os.path.exists(os.path.join(threads, "README.md")):
        with open(os.path.join(threads, "README.md"), "w", encoding="utf-8") as f:
            f.write(README)
    os.makedirs(os.path.join(threads, uid), exist_ok=True)
    files = []                                          # (source path, path under threads/<uid>/ or None)
    for s in sources:
        if os.path.isdir(s):
            for root, _, names in os.walk(s):
                files += [(os.path.join(root, n), os.path.relpath(os.path.join(root, n), s)) for n in sorted(names)]
        else:
            files.append((s, None))
    status = 0
    for src, rel in files:
        name = os.path.basename(src)
        m = DAY.match(name)
        is_output = os.path.basename(os.path.dirname(os.path.abspath(src))) == "outputs" and name.endswith(".txt")
        if not m or not (name.endswith(".jsonl") or is_output):
            continue                                    # not a log file: leave it
        if rel is not None:
            dest = os.path.join(threads, uid, rel)
        else:
            dest = os.path.join(threads, uid, f"{m.group(1)}-{m.group(2)}", *(["outputs"] if is_output else []), name)
        dest_dir = os.path.dirname(dest)
        with open(src, "rb") as f:
            new = f.read()
        if os.path.exists(dest):
            with open(dest, "rb") as f:
                old = f.read()
            if old == new:
                print(f"{dest}: already stored"); continue
            if not new.startswith(old):
                print(f"REFUSED {src}: differs from the stored {dest}, which is not just a shorter copy of it")
                status = 1; continue
        os.makedirs(dest_dir, exist_ok=True)
        shutil.copyfile(src, dest + ".tmp")
        os.replace(dest + ".tmp", dest)
        print(dest)
    return status

if __name__ == "__main__":
    sys.exit(main())
