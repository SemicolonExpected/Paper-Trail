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
