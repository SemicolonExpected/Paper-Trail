#!/usr/bin/env python3
"""ToolLog hook. Register for PreToolUse, PostToolUse and PostToolUseFailure.
Reads one hook event (JSON) on stdin and appends one JSON line. Never blocks the tool."""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from toollog_common import write_entry, as_text, redact, wants_help
if wants_help(sys.argv[1:]):
    print(__doc__); sys.exit(0)

try:
    ev = json.load(sys.stdin)
    name = ev.get("tool_name", "?")
    inp = ev.get("tool_input", {})
    cmd = inp.get("command") if name == "Bash" and isinstance(inp, dict) else None
    # Never log ToolLog's own writes (no recursion).
    if "toollog_" in json.dumps(inp):
        sys.exit(0)
    kind = ev.get("hook_event_name", "")
    event = {"PreToolUse": "started", "PostToolUseFailure": "failed"}.get(kind, "finished")
    entry = {
        "id": ev.get("tool_use_id") or None,
        "event": event,
        "source": "hook",
        "tool": name,
        "command": redact(cmd if cmd is not None else f"{name} {json.dumps(inp, ensure_ascii=False)}"),
    }
    if entry["id"] is None:
        del entry["id"]
    if event != "started":
        entry["output"] = redact(as_text(ev.get("tool_response", ev.get("error"))))
    write_entry(entry, ev.get("session_id"))
except Exception:
    pass
sys.exit(0)
