#!/usr/bin/env python3
"""Manual logging for agents without hooks. Pipe one JSON object on stdin:
{"command": "...", "output": "...", "event": "finished"|"failed"|"started", "id": "...", "sess_id": "..."}
Fields other than command are optional."""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from toollog_common import write_entry, redact, wants_help
if wants_help(sys.argv[1:]):
    print(__doc__); sys.exit(0)

e = json.load(sys.stdin)
entry = {"event": e.get("event", "finished"), "source": "manual",
         "tool": e.get("tool", ""), "command": redact(e["command"])}
if e.get("id"):
    entry["id"] = e["id"]
if "output" in e:
    entry["output"] = redact(e["output"])
print(write_entry(entry, e.get("sess_id")))
