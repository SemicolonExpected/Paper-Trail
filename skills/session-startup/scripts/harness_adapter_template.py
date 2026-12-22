#!/usr/bin/env python3
"""Adapter template, for a harness whose hook payloads a mapping in agent-harness.json can't describe (not JSON,
several events in one payload, values that need working out). Fill in the two functions, save it beside
agent-harness.json, and set "adapter": "<file name>" there in place of "mapping". Keep "capabilities" and
"samples"; the self-test runs the samples through this file.
  stdin = one raw payload              -> stdout = one neutral event as JSON (or nothing to skip it)
  --reply, stdin = a decision as JSON  -> stdout = {"stdout": ..., "stderr": ..., "exit": n} for the harness"""
import json, sys

def to_neutral(raw_text):
    raw = json.loads(raw_text)                      # change if the payload isn't JSON
    # Fill in. Required: event (before_tool | after_tool | tool_failed | session_start | file_changed) and session.
    # For tool events: tool, kind (write | edit | read | shell | browser | other), files [{"path", "op", "to"}]
    # (op: write | edit | add | delete | rename), command (shell), url (browser), output (text), cwd, call_id.
    return {"neutral": 1, "event": None, "session": "", "tool": "", "kind": "other", "files": [],
            "command": "", "output": "", "cwd": "", "call_id": "", "event_raw": ""}

def from_decision(d):
    # d: {"action": "deny" | "notify" | "none", "agent": text, "user": text, "event": ..., "event_raw": ...,
    #     "watch_paths": [...]}. Return what the hook should print and its exit code. Fill in.
    text = "\n\n".join(x for x in (d.get("agent"), d.get("user")) if x)
    if d["action"] == "deny":
        return {"stdout": "", "stderr": text, "exit": 2}     # many harnesses read exit 2 + stderr as "don't run it"
    if d["action"] == "notify":
        return {"stdout": text, "stderr": "", "exit": 0}
    return {"stdout": "", "stderr": "", "exit": 0}

if __name__ == "__main__":
    data = sys.stdin.read()
    if "--reply" in sys.argv:
        print(json.dumps(from_decision(json.loads(data))))
    else:
        n = to_neutral(data)
        if n and n.get("event"):
            print(json.dumps(n))
