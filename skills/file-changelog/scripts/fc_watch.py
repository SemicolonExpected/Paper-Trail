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
