#!/usr/bin/env python3
"""Check watched files by hand, from a start item, or from an agent without hooks.
Usage: fc_check.py --all [--trigger sessionstart] [--quiet]
       fc_check.py --before <path> [...]   before the agent writes: logs outside changes first
       fc_check.py --after <path> [...]    after the agent's write: logs the agent's change
       fc_check.py --read <path> [...]     after the agent reads: its copy is current again
       fc_check.py <path> [...] [--trigger manual]
--pending and --done still work as old names for --before and --after.
Exit 0 = fine, 1 = some files had errors,
     3 = (--before only) a file changed outside the agent since it last read it: the output says
         what to tell the user (TELL USER:) and how to go on; read the file again before writing."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fc_common as fc

args = sys.argv[1:]
trigger = None
if "--trigger" in args:
    i = args.index("--trigger"); trigger = args[i + 1]; del args[i:i + 2]
quiet = "--quiet" in args
before = "--before" in args or "--pending" in args
after = "--after" in args or "--done" in args
read = "--read" in args
paths = [a for a in args if not a.startswith("--")]
trigger = trigger or ("prewrite" if before else "agentwrite" if after else "read" if read else
                      "sessionstart" if "--all" in args else "manual")
stale = []
if "--all" in args:
    res = fc.check_all(trigger)
else:
    res = {}
    for p in paths:
        try:
            k = fc.check(p, trigger, auto_watch=not read or fc.WATCH_ON_READ)
        except Exception as e:
            k = f"error: {e}"
        st = fc.load_state(p)
        if before:
            if st and st.get("stale") and fc.GUARD != "off":
                stale.append(p)
            if not (stale and stale[-1] == p and fc.GUARD == "block"):
                fc.mark_pending(p)
        if after:
            fc.clear_pending(p)
        if read:
            fc.mark_seen(p)
        if k:
            res[fc.norm_path(p)] = k
errors = {p: k for p, k in res.items() if k.startswith("error")}
for p, k in errors.items():
    fc.log_error(f"check {p}: {k}")
if not quiet:
    if res:
        counts = {}
        for k in res.values():
            counts[k.split(":")[0]] = counts.get(k.split(":")[0], 0) + 1
        print("file-changelog: " + ", ".join(f"{n} {k}" for k, n in sorted(counts.items())))
    else:
        print("file-changelog: no changes")
for p in stale:
    agent, user = fc.stale_messages(p)
    first = fc.take_notice(p)
    print(f"STALE: {fc.norm_path(p)}")
    print(agent.replace("The user has been told:", "Tell the user:" if first else "The user was already told:", 1))
    if first:
        print("TELL USER: " + user)
for p, k in errors.items():
    print(f"ERROR: {p}: {k}", file=sys.stderr)
sys.exit(1 if errors else 3 if stale and fc.GUARD == "block" else 0)
