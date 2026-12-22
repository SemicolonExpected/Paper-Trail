# session-startup: scripts

The text of every script in `scripts/`, for when that folder is missing. Save each one into `AgentSettings/session-startup/scripts/` under the name given, exactly as written.

`scripts/harness.py`:

```python
#!/usr/bin/env python3
"""Neutral hook events: the one format every skill in this bundle reads, so no skill script knows any harness.
This file is the same in every skill (a copy each, so the skills stay independent).

The harness is described once, in <AgentSettings>/agent-harness.json, which the agent writes at install:
  capabilities  what the harness can do (hooks, blocking a call, telling sessions apart, detached processes)
  mapping       how to read its hook payloads and how to answer them (declarative, see the SKILL.md)
  or adapter    a script that does the same, for payloads a mapping can't describe
  samples       one payload per probe, used by the self-test
python3 -I harness.py selftest [--settings DIR]   check the description against the probes; prints PASS/FAIL lines
python3 -I harness.py show [--settings DIR] < payload.json   print the neutral event for one payload
python3 -I harness.py status [--settings DIR]     prints nothing when the description is in place and has passed

A neutral event: {"neutral": 1, "event": before_tool|after_tool|tool_failed|session_start|file_changed,
  "event_raw", "session", "agent_id", "tool", "kind": write|edit|read|shell|browser|other, "files": [{"path", "op",
  "to"}], "command", "url", "via", "input", "output" (text), "cwd", "call_id"}.
A decision: {"action": "deny"|"notify"|"none", "agent": text for the agent, "user": text for the user,
  "watch_paths": [...]}, turned into the harness's answer by reply()."""
import datetime, hashlib, json, os, re, subprocess, sys

V = 1
EVENTS = ("before_tool", "after_tool", "tool_failed", "session_start", "file_changed")
KINDS = ("write", "edit", "read", "shell", "browser", "other")
DEFAULT_CAPS = {"hooks": True, "can_block": False, "session_ids": "shared", "detached_processes": True,
                "user_messages": True}
PROBE_DIR = "/tmp/harness-probe"
# What each sample payload must turn into. "patch" and "browser" are needed only when the mapping lists such a tool.
PROBES = {
    "write": {"event": "before_tool", "kind": "write", "files": [(f"{PROBE_DIR}/new.txt", "write")]},
    "edit": {"event": "after_tool", "kind": "edit", "files": [(f"{PROBE_DIR}/a.txt", "edit")]},
    "shell": {"event": "before_tool", "kind": "shell", "command": f"cat {PROBE_DIR}/a.txt"},
    "session_start": {"event": "session_start"},
    "patch": {"event": "before_tool", "kind": "edit", "files": [(f"{PROBE_DIR}/a.txt", "edit"), (f"{PROBE_DIR}/b.txt", "add"),
                                                                (f"{PROBE_DIR}/c.txt", "delete")]},
    "browser": {"event": "after_tool", "kind": "browser", "output_has": "https://example.com/"},
}
OPTIONAL = {"patch": "patch", "browser": "browser"}   # probe -> what in the mapping makes it required

def path_of(settings_dir):
    return os.path.join(settings_dir, "agent-harness.json")

def load(settings_dir):
    try:
        with open(path_of(settings_dir), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None

def caps(h):
    c = dict(DEFAULT_CAPS)
    c.update((h or {}).get("capabilities") or {})
    return c

def get(obj, dotted):
    """A value by dotted path ("tool_input.file_path", "calls.0.name"); "" or "." means the object itself."""
    if not dotted or dotted == ".":
        return obj
    for part in str(dotted).split("."):
        if isinstance(obj, dict):
            obj = obj.get(part)
        elif isinstance(obj, list) and part.isdigit() and int(part) < len(obj):
            obj = obj[int(part)]
        else:
            return None
    return obj

def text_of(v):
    """A tool's output as text: a string, a list of content blocks, or a dict holding either."""
    if v is None:
        return ""
    if isinstance(v, str):
        return v
    if isinstance(v, list):
        return "\n".join(text_of(x) for x in v)
    if isinstance(v, dict):
        if isinstance(v.get("text"), str):
            return v["text"]
        for k in ("content", "result", "output", "stdout"):
            if k in v:
                return text_of(v[k])
        return json.dumps(v, ensure_ascii=False)
    return str(v)

def tool_spec(tools, name):
    if not name:
        return None
    if name in tools:
        return tools[name]
    for k, spec in tools.items():
        if k.startswith("re:") and re.fullmatch(k[3:], name):
            return spec
    return None

def parse_patch(text):
    """Files a patch touches: the "*** Update File:" envelope (Codex's apply_patch) or a unified/git diff."""
    out, cur = [], None
    for line in (text or "").splitlines():
        m = re.match(r"^\*\*\* (Add|Update|Delete) File: (.+)$", line)
        if m:
            cur = {"path": m.group(2).strip(), "op": {"Add": "add", "Update": "edit", "Delete": "delete"}[m.group(1)]}
            out.append(cur)
            continue
        m = re.match(r"^\*\*\* Move to: (.+)$", line)
        if m and cur:
            cur["op"], cur["to"] = "rename", m.group(1).strip()
            continue
    if out:
        return out
    old = None
    for line in (text or "").splitlines():
        if line.startswith("--- "):
            old = line[4:].split("\t")[0].strip()
        elif line.startswith("+++ ") and old is not None:
            new = line[4:].split("\t")[0].strip()
            strip = lambda p: p[2:] if p[:2] in ("a/", "b/") else p
            if new == "/dev/null":
                out.append({"path": strip(old), "op": "delete"})
            elif old == "/dev/null":
                out.append({"path": strip(new), "op": "add"})
            elif strip(old) != strip(new):
                out.append({"path": strip(old), "op": "rename", "to": strip(new)})
            else:
                out.append({"path": strip(new), "op": "edit"})
            old = None
    return out

def _abs(p, cwd):
    if not p:
        return p
    p = os.path.expanduser(str(p))
    return os.path.normpath(p if os.path.isabs(p) else os.path.join(cwd or os.getcwd(), p))

def run_adapter(h, settings_dir, args, data):
    a = h["adapter"]
    a = a if os.path.isabs(a) else os.path.join(settings_dir, a)
    r = subprocess.run([sys.executable, "-I", a] + args, input=data, capture_output=True, text=True, timeout=10)
    if r.returncode != 0:
        raise RuntimeError(f"adapter {os.path.basename(a)} exited {r.returncode}: {r.stderr.strip()[:300]}")
    return r.stdout

def read_payload(text, h):
    """A hook's stdin as a payload: JSON, or the text itself when an adapter reads a format that isn't JSON."""
    if h and h.get("adapter"):
        try:
            return json.loads(text)
        except ValueError:
            return text
    return json.loads(text)

def to_neutral(raw, h, settings_dir=""):
    """The neutral event for one hook payload, or None when the description doesn't cover it."""
    if isinstance(raw, dict) and raw.get("neutral") == V:
        return raw
    if not h:
        return None
    if h.get("adapter"):
        out = run_adapter(h, settings_dir, [], raw if isinstance(raw, str) else json.dumps(raw))
        n = json.loads(out) if out.strip() else None
        return n if isinstance(n, dict) and n.get("event") in EVENTS else None
    m = h.get("mapping") or {}
    ev_raw = get(raw, m.get("event_field", "event"))
    event = (m.get("events") or {}).get(str(ev_raw)) if ev_raw is not None else None
    if event not in EVENTS:
        return None
    n = {"neutral": V, "event": event, "event_raw": ev_raw}
    for k, p in (m.get("fields") or {}).items():
        n[k] = get(raw, p)
    n["input"] = n.get("input") if isinstance(n.get("input"), (dict, str)) else {}
    cwd = n.get("cwd") or os.getcwd()
    n["cwd"] = cwd
    tool = str(n.get("tool") or "")
    n["tool"] = tool
    spec = tool_spec(m.get("tools") or {}, tool) or {}
    n["kind"] = spec.get("kind", "other") if spec else ("other" if tool else "")
    inp = n["input"]
    files = []
    for key in ("path", "paths"):
        if key in spec:
            v = get(inp, spec[key])
            for p in (v if isinstance(v, list) else [v]):
                if p:
                    files.append({"path": _abs(p, cwd), "op": spec.get("op", "write" if n["kind"] == "write" else n["kind"])})
    if "patch" in spec:
        for f in parse_patch(text_of(get(inp, spec["patch"]))):
            f["path"] = _abs(f["path"], cwd)
            if f.get("to"):
                f["to"] = _abs(f["to"], cwd)
            files.append(f)
    if event == "file_changed" and m.get("changed_path_field"):
        p = get(raw, m["changed_path_field"])
        if p:
            files.append({"path": _abs(p, cwd), "op": "edit"})
    n["files"] = files
    if "command" in spec:
        n["command"] = text_of(get(inp, spec["command"]))
    if "url" in spec:
        n["url"] = get(inp, spec["url"])
    if "via" in spec:
        n["via"] = spec["via"]
    n["output"] = text_of(n.get("output"))
    n["session"] = str(n.get("session") or "")
    return n

def actor(n, c):
    """Who a read or write belongs to, when the harness tells sessions apart; None means one shared mark."""
    if c.get("session_ids") != "distinct":
        return None
    return f"{n.get('session', '')}/{n.get('agent_id') or ''}"

def _render(t, d):
    if isinstance(t, str):
        if t == "{watch_paths}":
            return d.get("watch_paths") or None
        s = t
        for k in ("agent", "user", "event_raw"):
            s = s.replace("{" + k + "}", str(d.get(k) or ""))
        return s or None
    if isinstance(t, dict):
        out = {}
        for k, v in t.items():
            r = _render(v, d)
            if r not in (None, {}, []):
                out[k] = r
        return out
    if isinstance(t, list):
        return [x for x in (_render(v, d) for v in t) if x not in (None, {}, [])]
    return t

def reply(decision, h, n, settings_dir=""):
    """(stdout, stderr, exit code) answering the harness. Blocking falls back to a notice where it can't block."""
    d = dict(decision or {})
    action = d.get("action") or "none"
    if action == "deny" and not caps(h).get("can_block"):
        action = "notify"
    d["event_raw"] = (n or {}).get("event_raw", "")
    if action == "none" and not d.get("watch_paths"):
        return "", "", 0
    if h and h.get("adapter"):
        out = run_adapter(h, settings_dir, ["--reply"], json.dumps(dict(d, action=action, event=(n or {}).get("event"))))
        r = json.loads(out or "{}")
        return r.get("stdout", ""), r.get("stderr", ""), int(r.get("exit", 0))
    reps = ((h or {}).get("mapping") or {}).get("replies") or {}
    ev = (n or {}).get("event", "")
    t = reps.get(f"{action}:{ev}") or reps.get(action) or {}
    body = _render(t.get("stdout"), d) if "stdout" in t else None
    stdout = json.dumps(body, ensure_ascii=False) if isinstance(body, (dict, list)) and body else (body or "")
    stderr = _render(t.get("stderr"), d) or "" if "stderr" in t else ""
    return stdout, stderr, int(t.get("exit", 0))

def emit(out):
    stdout, stderr, code = out
    if stdout:
        print(stdout)
    if stderr:
        print(stderr, file=sys.stderr)
    return code

def note_unmapped(state_dir, raw, h):
    """Count payloads the description didn't cover (event and tool names only, never content)."""
    try:
        m = (h or {}).get("mapping") or {}
        ev = get(raw, m.get("event_field", "hook_event_name")) if isinstance(raw, dict) else None
        os.makedirs(state_dir, exist_ok=True)
        p = os.path.join(state_dir, "unmapped.log")
        if os.path.exists(p) and os.path.getsize(p) > 200_000:
            return
        with open(p, "a", encoding="utf-8") as f:
            f.write(f"{datetime.datetime.now().astimezone().isoformat(timespec='seconds')} "
                    f"{'no agent-harness.json' if not h else 'unmapped'} event={str(ev)[:60]!r} keys={sorted(raw)[:12] if isinstance(raw, dict) else type(raw).__name__}\n")
    except Exception:
        pass

def digest(h):
    keep = {k: h.get(k) for k in ("capabilities", "mapping", "adapter", "samples")}
    return hashlib.sha256(json.dumps(keep, sort_keys=True).encode()).hexdigest()[:16]

def selftest(settings_dir):
    """Run every probe; return (passed, lines). Writes agent-harness.selftest.json when everything passes."""
    h = load(settings_dir)
    lines = []
    if not h:
        return False, [f"FAIL no {path_of(settings_dir)}"]
    samples = h.get("samples") or {}
    tools = ((h.get("mapping") or {}).get("tools") or {}).values()
    need = set(PROBES) - set(OPTIONAL)
    if any("patch" in t for t in tools) or "patch" in samples:
        need.add("patch")
    if any(t.get("kind") == "browser" for t in tools) or "browser" in samples:
        need.add("browser")
    if h.get("adapter"):
        need |= {k for k in OPTIONAL if k in samples}
    ok = True
    for name in sorted(need):
        want = PROBES[name]
        if name not in samples:
            lines.append(f"FAIL {name}: no sample payload"); ok = False; continue
        try:
            n = to_neutral(samples[name], h, settings_dir)
        except Exception as e:
            lines.append(f"FAIL {name}: {type(e).__name__}: {e}"); ok = False; continue
        bad = []
        if not n:
            bad.append("not recognised (event name not in mapping.events?)")
        else:
            if n.get("event") != want["event"]:
                bad.append(f"event {n.get('event')!r}, want {want['event']!r}")
            if n.get("session") != "probe-session":
                bad.append(f"session {n.get('session')!r}, want 'probe-session'")
            if "kind" in want and n.get("kind") != want["kind"]:
                bad.append(f"kind {n.get('kind')!r}, want {want['kind']!r}")
            if "files" in want:
                got = sorted((f["path"], f["op"]) for f in n.get("files", []))
                exp = sorted(want["files"])
                if name in ("write", "edit"):     # a whole-file tool may call it write or edit
                    got = sorted(p for p, _ in got); exp = sorted(p for p, _ in exp)
                if got != exp:
                    bad.append(f"files {got}, want {exp}")
            if "command" in want and (n.get("command") or "").strip() != want["command"]:
                bad.append(f"command {n.get('command')!r}, want {want['command']!r}")
            if "output_has" in want and want["output_has"] not in (n.get("output") or ""):
                bad.append("output doesn't hold the page address")
        if not bad and name in ("write", "session_start"):
            for action in ("deny", "notify"):
                if action == "deny" and not caps(h).get("can_block"):
                    continue
                try:
                    so, se, code = reply({"action": action, "agent": "PROBE-AGENT", "user": "PROBE-USER"}, h, n, settings_dir)
                except Exception as e:
                    bad.append(f"{action} answer: {type(e).__name__}: {e}"); continue
                both = so + se
                if "PROBE-AGENT" not in both:
                    bad.append(f"{action} answer doesn't carry the text for the agent")
                if caps(h).get("user_messages") and "PROBE-USER" not in both:
                    bad.append(f"{action} answer doesn't carry the text for the user")
                if action == "deny" and code == 0 and "PROBE-AGENT" not in so:
                    bad.append("deny answer neither exits non-zero nor says deny in its output")
        if bad:
            ok = False
            lines.append(f"FAIL {name}: " + "; ".join(bad))
        else:
            lines.append(f"PASS {name}")
    if ok:
        rec = {"digest": digest(h), "passed": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
               "harness": h.get("harness", "")}
        tmp = path_of(settings_dir) + ".selftest.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(rec, f)
        os.replace(tmp, os.path.join(settings_dir, "agent-harness.selftest.json"))
    return ok, lines

def status(settings_dir, hooks_wanted=True):
    """Install-check lines for the harness description; empty when it is in place and has passed."""
    h = load(settings_dir)
    if h is None:
        if os.path.exists(path_of(settings_dir)):
            return ["TODO: agent-harness.json can't be read as JSON: fix it, then run harness.py selftest"]
        return [f"TODO: describe this harness in {path_of(settings_dir)} (see the Harness section), then run harness.py selftest"]
    try:
        rec = json.load(open(os.path.join(settings_dir, "agent-harness.selftest.json"), encoding="utf-8"))
    except (OSError, ValueError):
        rec = {}
    if rec.get("digest") != digest(h):
        return ["TODO: run harness.py selftest (agent-harness.json is new or changed since it last passed)"]
    return []

def main():
    a = sys.argv[1:]
    sd = a[a.index("--settings") + 1] if "--settings" in a else os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    if a[:1] == ["selftest"]:
        ok, lines = selftest(sd)
        print("\n".join(lines))
        print("selftest passed" if ok else "selftest failed: fix agent-harness.json, or use a template (see the Harness section)")
        return 0 if ok else 1
    if a[:1] == ["show"]:
        h = load(sd)
        n = to_neutral(json.loads(sys.stdin.read()), h, sd)
        print(json.dumps(n, indent=2, ensure_ascii=False) if n else "not recognised")
        return 0 if n else 1
    if a[:1] == ["status"]:
        lines = status(sd)
        print("\n".join(lines)) if lines else None
        return 10 if lines else 0
    print(__doc__)
    return 2

if __name__ == "__main__":
    sys.exit(main())
```

`scripts/harness_adapter_template.py`:

```python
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
```

`scripts/harness_claude_code.json`:

```json
{
  "harness": "claude-code",
  "note": "Template for Claude Code. Copy to <AgentSettings>/agent-harness.json only if your own description fails the self-test. session_ids is 'shared' because subagents' hook payloads are assumed to carry the parent's session_id (not checked).",
  "capabilities": {"hooks": true, "can_block": true, "session_ids": "shared", "detached_processes": true, "user_messages": true},
  "mapping": {
    "event_field": "hook_event_name",
    "events": {"PreToolUse": "before_tool", "PostToolUse": "after_tool", "PostToolUseFailure": "tool_failed",
               "SessionStart": "session_start", "FileChanged": "file_changed"},
    "fields": {"session": "session_id", "agent_id": "agent_id", "tool": "tool_name", "input": "tool_input",
               "output": "tool_response", "cwd": "cwd", "call_id": "tool_use_id", "source": "source"},
    "changed_path_field": "file_path",
    "tools": {
      "Write": {"kind": "write", "path": "file_path"},
      "Edit": {"kind": "edit", "path": "file_path"},
      "MultiEdit": {"kind": "edit", "path": "file_path"},
      "NotebookEdit": {"kind": "edit", "path": "notebook_path"},
      "Read": {"kind": "read", "path": "file_path"},
      "Bash": {"kind": "shell", "command": "command"},
      "PowerShell": {"kind": "shell", "command": "command"},
      "re:mcp__.*browser.*|mcp__claude-in-chrome__.*|mcp__playwright__.*": {"kind": "browser", "url": "url"}
    },
    "replies": {
      "deny": {"stdout": {"hookSpecificOutput": {"hookEventName": "{event_raw}", "permissionDecision": "deny",
                                                 "permissionDecisionReason": "{agent}"}, "systemMessage": "{user}"}},
      "notify": {"stdout": {"hookSpecificOutput": {"hookEventName": "{event_raw}", "additionalContext": "{agent}",
                                                   "watchPaths": "{watch_paths}"}, "systemMessage": "{user}"}},
      "none:file_changed": {"stdout": {"watchPaths": "{watch_paths}"}},
      "none": {"stdout": {"hookSpecificOutput": {"hookEventName": "{event_raw}", "watchPaths": "{watch_paths}"}}}
    }
  },
  "samples": {
    "write": {"session_id": "probe-session", "hook_event_name": "PreToolUse", "tool_name": "Write", "cwd": "/tmp/harness-probe",
              "tool_input": {"file_path": "/tmp/harness-probe/new.txt", "content": "probe"}, "tool_use_id": "toolu_probe_1"},
    "edit": {"session_id": "probe-session", "hook_event_name": "PostToolUse", "tool_name": "Edit", "cwd": "/tmp/harness-probe",
             "tool_input": {"file_path": "/tmp/harness-probe/a.txt", "old_string": "a", "new_string": "b"},
             "tool_response": {"filePath": "/tmp/harness-probe/a.txt"}, "tool_use_id": "toolu_probe_2"},
    "shell": {"session_id": "probe-session", "hook_event_name": "PreToolUse", "tool_name": "Bash", "cwd": "/tmp/harness-probe",
              "tool_input": {"command": "cat /tmp/harness-probe/a.txt"}, "tool_use_id": "toolu_probe_3"},
    "session_start": {"session_id": "probe-session", "hook_event_name": "SessionStart", "source": "startup", "cwd": "/tmp/harness-probe"},
    "browser": {"session_id": "probe-session", "hook_event_name": "PostToolUse", "tool_name": "mcp__remote-browser__browser_navigate",
                "tool_input": {"url": "https://example.com/"}, "cwd": "/tmp/harness-probe",
                "tool_response": "### Page\n- Page URL: https://example.com/\n- Page Title: Example Domain\n"}
  }
}
```

`scripts/startup_install.py`:

```python
#!/usr/bin/env python3
"""session-startup install helper.
startup_install.py detect                 report start-up aggregators that already exist (JSON)
startup_install.py set-default <skill>    set defaultStartAggregationSkill in agent-startup.env
startup_install.py get-default            print it (empty if unset)
startup_install.py register <file> <NN-name>   copy a start item into startup.d (owner-only permissions)
startup_install.py unregister <NN-name> [--disable]   remove it (or keep it, renamed .disabled)
startup_install.py route <skill-name>     which aggregator a skill's start item goes to: a name, or "ask"
startup_install.py hook-json              the Claude Code SessionStart hook block for this install
startup_install.py check                  prints only what isn't ready: MISSING:, ASK: (with the choices), TODO:.
                                          Nothing printed = ready. Exit 0 = ready, 10 = something to ask or do
startup_install.py init                   create startup.d and .env (defaults for unset settings), add the index line"""
import fnmatch, glob, json, os, re, shutil, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import harness                    # neutral hook events (same file in every skill)

def load_env():
    path = os.environ.get("STARTUP_ENV") or os.path.join(os.path.dirname(HERE), ".env")
    vals = {}
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    v = v.strip()
                    if len(v) >= 2 and v[0] == v[-1] and v[0] in "'\"":   # one pair of surrounding quotes
                        v = v[1:-1]
                    vals[k.strip()] = v
    vals.update({k: v for k, v in os.environ.items() if k.startswith("STARTUP_") or k in ("AGENT_SETTINGS_DIR", "AGENT_HOME")})
    return vals

CFG = load_env()
ROOT = os.path.abspath(CFG.get("STARTUP_DIR", os.path.dirname(HERE)))
ITEMS = os.path.join(ROOT, "startup.d")
SETTINGS_DIR = os.path.abspath(CFG.get("AGENT_SETTINGS_DIR", os.path.dirname(ROOT)))   # AgentSettings
ENV_FILE = os.environ.get("STARTUP_ENV") or os.path.join(os.path.dirname(HERE), ".env")
SHARED_ENV = os.path.abspath(CFG.get("STARTUP_SHARED_ENV", os.path.join(SETTINGS_DIR, "agent-startup.env")))
SKILL = "session-startup"
DEFAULTS = [
    ("STARTUP_LOG_LEVEL", "warn", "off | warn | all: what goes in Logs/StartUp (warn = errors and warnings only)"),
    ("STARTUP_NOTIFY", "errors", "errors | warn | off: what the user is told about at session start"),
    ("STARTUP_TIMEOUT", "20", "seconds each start item may run (an item can set its own with a '# timeout: N' line)"),
    ("STARTUP_PARALLEL", "8", "how many start items may run at the same time (each is its own process either way)"),
    ("STARTUP_ROUTING", "ask_if_unsure", "always_ask | rules | ask_if_unsure: where other skills' start items go"),
    ("STARTUP_AGENT", "ClaudeCode", "agent product name for the log file name, no spaces or dashes"),
    ("STARTUP_TZ", "", "IANA time zone for log times; empty = the machine's"),
]
KEY = "defaultStartAggregationSkill"
START_WORDS = re.compile(r"(?i)(session ?start|on (session )?(start|resume)|at start-?up|start-?up|when (a|the|each|every) (new )?session (starts|begins|resumes)|start of (each|every) session)")

def get_default():
    if os.path.exists(SHARED_ENV):
        with open(SHARED_ENV, encoding="utf-8") as f:
            for line in f:
                if line.strip().startswith(KEY + "="):
                    return line.split("=", 1)[1].strip().strip('"').strip("'")
    return ""

def set_default(name):
    lines = open(SHARED_ENV, encoding="utf-8").read().splitlines() if os.path.exists(SHARED_ENV) else [
        "# Shared by the user's agent skills. Read by any skill with a start-up step."]
    lines = [l for l in lines if not l.strip().startswith(KEY + "=")] + [f"{KEY}={name}"]
    os.makedirs(os.path.dirname(SHARED_ENV), exist_ok=True)
    tmp = SHARED_ENV + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    os.replace(tmp, SHARED_ENV)

def settings_files():
    proj = os.environ.get("CLAUDE_PROJECT_DIR", os.getcwd())
    return [os.path.expanduser("~/.claude/settings.json"), os.path.join(proj, ".claude", "settings.json"),
            os.path.join(proj, ".claude", "settings.local.json")]

def detect():
    found = {"defaultStartAggregationSkill": get_default(), "shared_env": SHARED_ENV,
             "session_start_hooks": [], "instruction_lines": [], "other_startup_folders": [], "cron_reboot": []}
    me = os.path.join(HERE, "startup_run.py")
    for sf in settings_files():
        try:
            data = json.load(open(sf, encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for group in (data.get("hooks", {}) or {}).get("SessionStart", []) or []:
            for h in group.get("hooks", []):
                cmd = h.get("command", "") or h.get("tool", "")
                found["session_start_hooks"].append({"file": sf, "matcher": group.get("matcher", ""),
                                                     "command": cmd, "ours": "startup_run.py" in cmd and me in cmd})
    proj = os.environ.get("CLAUDE_PROJECT_DIR", os.getcwd())
    for doc in [os.path.expanduser("~/.claude/CLAUDE.md"), os.path.join(proj, "CLAUDE.md"),
                os.path.join(proj, ".claude", "CLAUDE.md"), os.path.join(proj, "AGENTS.md")]:
        try:
            for i, line in enumerate(open(doc, encoding="utf-8", errors="replace"), 1):
                if START_WORDS.search(line):
                    found["instruction_lines"].append({"file": doc, "line": i, "text": line.strip()[:200]})
        except OSError:
            pass
    shared = os.path.dirname(ROOT)
    for d in glob.glob(os.path.join(shared, "**", "startup.d"), recursive=True):
        if os.path.abspath(d) != ITEMS:
            found["other_startup_folders"].append(d)
    try:
        cron = subprocess.run(["crontab", "-l"], capture_output=True, text=True, timeout=5).stdout
        found["cron_reboot"] = [l for l in cron.splitlines() if l.strip().startswith("@reboot")]
    except (OSError, subprocess.SubprocessError):
        pass
    found["other_aggregator_found"] = bool(
        [h for h in found["session_start_hooks"] if not h["ours"]] or found["instruction_lines"]
        or found["other_startup_folders"] or found["cron_reboot"]
        or (found["defaultStartAggregationSkill"] not in ("", "session-startup")))
    return found

def route(skill):
    mode = CFG.get("STARTUP_ROUTING", "ask_if_unsure").lower()
    default = get_default()
    if mode == "always_ask":
        return "ask"
    conf = os.path.join(ROOT, "routing.conf")
    if os.path.exists(conf):
        for line in open(conf, encoding="utf-8"):
            line = line.split("#", 1)[0].strip()
            if "=" in line:
                pat, target = (x.strip() for x in line.split("=", 1))
                if fnmatch.fnmatch(skill, pat):
                    return target
    if mode == "rules" and default:
        return default
    if mode == "ask_if_unsure" and default and not detect()["other_aggregator_found"]:
        return default               # only one aggregator: nothing to be unsure about
    return "ask"

def hooks_installed():
    me = os.path.join(HERE, "startup_run.py")
    for sf in settings_files():
        try:
            if me in open(sf, encoding="utf-8").read():
                return True
        except OSError:
            pass
    return False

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
    d = detect()
    default = d["defaultStartAggregationSkill"]
    if default == "":
        if d["other_aggregator_found"]:
            found = []
            found += [f"SessionStart hook: {h['command']}" for h in d["session_start_hooks"] if not h["ours"]]
            found += [f"{os.path.basename(x['file'])} line {x['line']}: {x['text']}" for x in d["instruction_lines"]]
            found += [f"start-up folder: {x}" for x in d["other_startup_folders"]]
            found += [f"cron: {x}" for x in d["cron_reboot"]]
            out.append("ASK: START_AGGREGATOR: You already have start-up steps (" + "; ".join(found[:5])
                       + (f"; and {len(found) - 5} more" if len(found) > 5 else "")
                       + "). Should session-startup replace that, run alongside it with rules for which start items "
                       "go where, or not be installed? replace | alongside | skip"); code = code or 10
        else:
            out.append("TODO: no other start-up aggregator found: run set-default session-startup"); code = code or 10
    elif default != SKILL:
        out.append(f"NOTE: defaultStartAggregationSkill is {default}; session-startup runs alongside it "
                   "(see STARTUP_ROUTING and routing.conf)")
    if not os.path.exists(ENV_FILE):
        out.append("TODO: run startup_install.py init"); code = code or 10
    hl, has_hooks = harness_lines(SETTINGS_DIR)
    for l in hl:
        out.append(l); code = code or 10
    if default in ("", SKILL) and has_hooks and not hooks_installed():
        out.append("TODO: SessionStart hook not in settings.json: show the user hook-json and add it only with "
                   "their yes (agents without hooks run startup_run.py at the start of each session)"); code = code or 10
    for line in out:
        print(line)
    return code

def index_line(text):
    idx = os.path.join(SETTINGS_DIR, "INDEX.md")
    try:
        fd = os.open(idx, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
        os.write(fd, b"# Agent settings index\n\nOne line per skill, added when it is installed (append-only, newest last).\n"
                     b"Each line: date, skill, what it does, where its settings and data are, its start item and\n"
                     b"backup batch, and how to turn it off.\n\n")
        os.close(fd)
    except FileExistsError:
        pass
    fd = os.open(idx, os.O_WRONLY | os.O_APPEND, 0o644)
    try:
        os.write(fd, (text + "\n").encode("utf-8"))
    finally:
        os.close(fd)

def init():
    os.makedirs(ITEMS, exist_ok=True)
    vals = load_env() if os.path.exists(ENV_FILE) else {}
    missing = [(k, v, c) for k, v, c in DEFAULTS if k not in vals]
    if missing:
        with open(ENV_FILE, "a", encoding="utf-8") as f:
            if f.tell() == 0:
                f.write("# session-startup settings. Environment variables with the same names override these.\n")
            for k, v, c in missing:
                f.write(f"# {c}\n{k}={v}\n")
    if not os.path.exists(os.path.join(ROOT, "routing.conf")):
        with open(os.path.join(ROOT, "routing.conf"), "w", encoding="utf-8") as f:
            f.write("# Which start-up aggregator each skill's start item goes to (used when STARTUP_ROUTING is rules\n"
                    "# or ask_if_unsure). One rule per line: <skill name glob> = <aggregator name>\n"
                    "# Example:  file-changelog = session-startup\n")
    marker = os.path.join(ROOT, ".installed")
    if not os.path.exists(marker):
        log_dir = CFG.get("STARTUP_LOG_DIR", os.path.join(os.path.dirname(SETTINGS_DIR), "Logs", "StartUp"))
        index_line(f"- {time.strftime('%Y-%m-%d')} · session-startup · runs every start item in startup.d at session "
                   f"start, in order, each with a time limit, and tells you only about problems · settings {ROOT} "
                   f"(.env, routing.conf, startup.d/) · default aggregator in {SHARED_ENV} · logs {log_dir} · "
                   "off: remove startup_run.py from settings.json; turn one item off by renaming it to end in .disabled")
        open(marker, "w").write(time.strftime("%Y-%m-%dT%H:%M:%S%z") + "\n")
        print("index line added")
    print("ready: " + ITEMS)
    return 0

def main():
    a = sys.argv[1:]
    cmd = a[0] if a else ""
    if cmd == "check":
        return check()
    if cmd == "init":
        return init()
    if cmd == "detect":
        print(json.dumps(detect(), indent=1))
    elif cmd == "get-default":
        print(get_default())
    elif cmd == "set-default" and len(a) == 2:
        set_default(a[1]); print(f"{KEY}={a[1]} in {SHARED_ENV}")
    elif cmd == "register" and len(a) == 3:
        if not re.match(r"^\d{2,3}-[\w.\-]+$", a[2]):
            print("name must look like 30-file-changelog.sh"); return 2
        os.makedirs(ITEMS, exist_ok=True)
        dest = os.path.join(ITEMS, a[2])
        shutil.copyfile(a[1], dest)
        os.chmod(dest, 0o700)
        print("registered " + dest)
    elif cmd == "unregister" and len(a) >= 2:
        p = os.path.join(ITEMS, a[1])
        if not os.path.exists(p):
            print("not registered: " + a[1]); return 1
        if "--disable" in a:
            os.replace(p, p + ".disabled"); print("disabled " + p)
        else:
            os.remove(p); print("removed " + p)
    elif cmd == "route" and len(a) == 2:
        print(route(a[1]))
    elif cmd == "hook-json":
        run = os.path.join(HERE, "startup_run.py")
        if other_harness(SETTINGS_DIR, f"python3 -I {run} --hook", ["session_start (allow it up to 300 seconds)"]):
            return 0
        print(json.dumps({"hooks": {"SessionStart": [{"hooks": [
            {"type": "command", "command": f"python3 -I {run} --hook", "timeout": 300}]}]}}, indent=2))
    else:
        print(__doc__); return 2
    return 0

if __name__ == "__main__":
    sys.exit(main())
```

`scripts/startup_run.py`:

```python
#!/usr/bin/env python3
"""session-startup runner. Starts every item in startup.d at once, each as its own detached process
with its own time limit, logs by log level, and reports only what needs attention.
One item failing, hanging or being killed never stops or delays the others.
Usage: startup_run.py [--hook] [--source startup|resume|clear|compact|fork|manual] [--list]
--hook: read the harness's session-start payload on stdin (turned into a neutral event by harness.py)
        and answer in the harness's own format (text for the user, text for the agent). Prints nothing when all is well.
Item header lines (optional, in the first 2,000 characters):
  # timeout: N             seconds this item may run (default STARTUP_TIMEOUT)
  # after: 10-a, 20-b      start only once these items finished ok (otherwise it is skipped, and logged)
  # once: day | session    run at most once per day or per session; a rerun skips it if it finished ok
Item protocol: exit 0 = ok, 1 = warning, 2 or more (or killed, or timed out) = error.
Lines an item prints on stdout:  NOTIFY: <text>  tell the user
                                 CONTEXT: <text> tell the agent (costs tokens; keep it short)
                                 WATCHPATH: <absolute path>  (Claude Code: watch this file for FileChanged)
Stderr lines starting ERROR: or WARN: raise the item's status to that level.
If the runner itself is stopped (say the agent's host kills it), started items keep running to the end;
the next run logs how they finished and doesn't start one that is still running."""
import datetime, json, os, re, signal, stat, subprocess, sys, time
from zoneinfo import ZoneInfo

HERE = os.path.dirname(os.path.abspath(__file__))

def load_env():
    path = os.environ.get("STARTUP_ENV") or os.path.join(os.path.dirname(HERE), ".env")
    vals = {}
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    v = v.strip()
                    if len(v) >= 2 and v[0] == v[-1] and v[0] in "'\"":   # one pair of surrounding quotes
                        v = v[1:-1]
                    vals[k.strip()] = v
    vals.update({k: v for k, v in os.environ.items() if k.startswith("STARTUP_") or k in ("AGENT_SETTINGS_DIR", "AGENT_HOME")})
    return vals

CFG = load_env()
ROOT = os.path.abspath(CFG.get("STARTUP_DIR", os.path.dirname(HERE)))            # AgentSettings/session-startup
ITEMS = os.path.join(ROOT, "startup.d")
RUNS = os.path.join(ROOT, ".runs")       # per item: .in .out .err .rc .pid (outlive the runner)
DONE = os.path.join(ROOT, ".done")       # once: markers
SETTINGS_DIR = os.path.abspath(CFG.get("AGENT_SETTINGS_DIR", os.path.dirname(ROOT)))             # AgentSettings
DETACH = True                            # each item in its own process group (off where the harness forbids it)
sys.path.insert(0, HERE)
import harness                           # neutral hook events (same file in every skill)
HOME_DIR = os.path.abspath(CFG.get("AGENT_HOME", os.path.dirname(SETTINGS_DIR)))                  # holds Logs/
LOG_DIR = os.path.abspath(CFG.get("STARTUP_LOG_DIR", os.path.join(HOME_DIR, "Logs", "StartUp")))
LEVEL = {"none": "off", "debug": "warn", "errors": "warn"}.get(CFG.get("STARTUP_LOG_LEVEL", "warn").lower(),
                                                              CFG.get("STARTUP_LOG_LEVEL", "warn").lower())
NOTIFY = CFG.get("STARTUP_NOTIFY", "errors").lower()        # errors | warn | off
TIMEOUT = float(CFG.get("STARTUP_TIMEOUT", "20"))            # seconds per item
PARALLEL = max(1, int(CFG.get("STARTUP_PARALLEL", "8")))     # items running at the same time
AGENT = CFG.get("STARTUP_AGENT", "ClaudeCode")
SESSION = CFG.get("STARTUP_SESSION", "session")
TZ = CFG.get("STARTUP_TZ", "")
NAME = re.compile(r"^\d{2,3}-[\w.\-]+$")
SKIP_SUFFIX = (".disabled", ".off", "~", ".bak", ".md", ".txt")

def now():
    return datetime.datetime.now(ZoneInfo(TZ)) if TZ else datetime.datetime.now().astimezone()

def items():
    if not os.path.isdir(ITEMS):
        return []
    return sorted(f for f in os.listdir(ITEMS) if NAME.match(f) and not f.endswith(SKIP_SUFFIX)
                  and os.path.isfile(os.path.join(ITEMS, f)))

def meta(path):
    """Header settings of an item: timeout, after, once."""
    m = {"timeout": TIMEOUT, "after": [], "once": ""}
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            head = f.read(2000)
    except OSError:
        return m
    t = re.search(r"^#\s*timeout:\s*(\d+(?:\.\d+)?)", head, re.M)
    if t:
        m["timeout"] = float(t.group(1))
    a = re.search(r"^#\s*after:\s*(.+)$", head, re.M)
    if a:
        m["after"] = [x.strip() for x in a.group(1).split(",") if x.strip()]
    o = re.search(r"^#\s*once:\s*(day|session)\s*$", head, re.M)
    if o:
        m["once"] = o.group(1)
    return m

def unsafe(path):
    """Items run automatically, so refuse ones that someone else could have changed."""
    if os.name != "posix":
        return None
    st = os.stat(path)
    if st.st_uid != os.getuid():
        return "not owned by you"
    if st.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
        return "writable by others (chmod go-w to allow it)"
    return None

def command(path):
    if path.endswith(".py"):
        return [sys.executable, "-I", path]
    if path.endswith(".sh"):
        return ["bash", path]
    if os.access(path, os.X_OK):
        return [path]
    return None

def files(name):
    b = os.path.join(RUNS, name)
    return {k: f"{b}.{k}" for k in ("in", "out", "err", "rc", "pid")}

def alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except (OSError, ValueError):
        return False

def read(p):
    try:
        with open(p, "rb") as f:
            return f.read().decode("utf-8", "replace")
    except OSError:
        return ""

def clear(name):
    for p in files(name).values():
        try:
            os.remove(p)
        except FileNotFoundError:
            pass

def once_key(m, sid):
    if m["once"] == "day":
        return f"{now():%Y%m%d}"
    if m["once"] == "session":
        return re.sub(r"[^\w\-]", "_", sid or "nosession")
    return ""

def skipped(name, status, why):
    return {"item": name, "command": "", "status": status, "exit": None, "secs": 0.0,
            "output": why, "stdout": "", "stderr": ""}

def result_from_files(name, res):
    """Fill a result from the item's files once it has stopped."""
    f = files(name)
    out, err = read(f["out"]), read(f["err"])
    rc = read(f["rc"]).strip()
    res["stdout"], res["stderr"] = out, err
    res["output"] = out + (("\n" if out and err else "") + err if err else "")
    if res["exit"] is None:
        res["exit"] = int(rc) if rc.lstrip("-").isdigit() else "unknown"
        if res["exit"] != 0:
            res["status"] = "warn" if res["exit"] == 1 else "error"
    if res["status"] != "error" and re.search(r"^ERROR:", err, re.M):
        res["status"] = "error"
    elif res["status"] == "ok" and re.search(r"^WARN(ING)?:", err, re.M):
        res["status"] = "warn"
    return res

def leftovers():
    """Items an earlier runner started but didn't see finish. Returns (results to log, names still running)."""
    results, running = [], set()
    if not os.path.isdir(RUNS):
        return results, running
    for fn in sorted(os.listdir(RUNS)):
        if not fn.endswith(".pid"):
            continue
        name = fn[:-4]
        f = files(name)
        try:
            pid_s, started_s = read(f["pid"]).split()
            pid, started = int(pid_s), float(started_s)
        except ValueError:
            clear(name); continue
        m = meta(os.path.join(ITEMS, name))
        age = time.time() - started
        if os.path.exists(f["rc"]) or not alive(pid):
            res = {"item": name, "command": "(started by an earlier run that stopped before this item finished)",
                   "status": "ok", "exit": None, "secs": round(age, 2)}
            if not os.path.exists(f["rc"]):
                res.update(status="error", exit="unknown (it stopped without an exit status)")
            results.append(result_from_files(name, res))
            clear(name)
        elif age > m["timeout"]:
            try:
                os.killpg(pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
            r = skipped(name, "error", f"still running {age:.0f} s after an earlier start, past its "
                                       f"{m['timeout']:g} s limit; stopped it, and it starts again next time")
            r.update(exit="timeout", command="(started by an earlier run)")
            results.append(r)
            clear(name)
            running.add(name)          # don't start it again in this same run
        else:
            running.add(name)
    return results, running

def launch(name, stdin_text, source, sid):
    path = os.path.join(ITEMS, name)
    res = {"item": name, "command": "", "status": "ok", "exit": None, "output": "", "secs": 0.0, "t0": time.time()}
    why = unsafe(path)
    cmd = command(path)
    if why or not cmd:
        res.update(status="warn", output=f"not run: {why or 'not .py, .sh or executable'}")
        return res, None
    res["command"] = " ".join(cmd)
    os.makedirs(RUNS, exist_ok=True)
    clear(name)
    f = files(name)
    with open(f["in"], "w", encoding="utf-8") as fh:
        fh.write(stdin_text)
    env = dict(os.environ, STARTUP_SOURCE=source, STARTUP_SESSION_ID=sid or "", STARTUP_ITEM=name,
               STARTUP_RC=f["rc"])
    if os.name == "posix":
        # The wrapper writes the exit status itself, so it is known even if this runner is gone by then.
        wrap = ["bash", "-c", '"$@" <"$0.in" >"$0.out" 2>"$0.err"; echo $? >"$STARTUP_RC.tmp" && mv "$STARTUP_RC.tmp" "$STARTUP_RC"',
                os.path.join(RUNS, name)] + cmd
        try:   # its own process group, so a timeout stops the item and everything it started
            p = subprocess.Popen(wrap, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                 env=env, cwd=ITEMS, start_new_session=DETACH)
        except OSError:   # a sandbox that forbids new sessions: run it in ours
            p = subprocess.Popen(wrap, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                 env=env, cwd=ITEMS)
    else:   # not tested: Windows has no setsid; the item is still its own process
        p = subprocess.Popen(cmd, stdin=open(f["in"], "rb"), stdout=open(f["out"], "wb"), stderr=open(f["err"], "wb"),
                             env=env, cwd=ITEMS, creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
    with open(f["pid"], "w") as fh:
        fh.write(f"{p.pid} {res['t0']}")
    return res, p

def stop(p):
    try:
        if not DETACH:
            raise AttributeError     # not its own group: stop just the item
        os.killpg(p.pid, signal.SIGTERM)
        p.wait(timeout=2)
    except (subprocess.TimeoutExpired, ProcessLookupError, PermissionError, AttributeError):
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError, AttributeError):
            p.kill()
        p.wait()

def run_all(stdin_text, source, sid):
    results, running_elsewhere = leftovers()
    names = items()
    todo, status = [], {}
    for name in names:
        m = meta(os.path.join(ITEMS, name))
        key = once_key(m, sid)
        if key and os.path.exists(os.path.join(DONE, f"{name}.{key}")):
            results.append(skipped(name, "ok", f"skipped: already done this {m['once']}"))
            status[name] = "ok"
        elif any(r["item"] == name and r["command"].startswith("(started by an earlier run that stopped") for r in results):
            status[name] = next(r["status"] for r in results if r["item"] == name)   # finished since: don't redo it now
        elif name in running_elsewhere:
            if not any(r["item"] == name for r in results):
                results.append(skipped(name, "ok", "skipped: still running from an earlier start"))
            status[name] = "running"
        else:
            todo.append((name, m, key))
    active = {}
    while todo or active:
        for entry in list(todo):
            name, m, key = entry
            deps = [d for d in m["after"] if d in names]
            failed = [d for d in deps if status.get(d) not in (None, "ok")]
            if failed:
                todo.remove(entry)
                status[name] = "skipped"
                results.append(skipped(name, "warn", f"not run: it runs after {', '.join(failed)}, which didn't finish ok"))
                continue
            if all(status.get(d) == "ok" for d in deps) and len(active) < PARALLEL:
                todo.remove(entry)
                res, p = launch(name, stdin_text, source, sid)
                if p is None:
                    status[name] = res["status"]; results.append(res)
                else:
                    active[name] = (res, p, m, key)
        for name, (res, p, m, key) in list(active.items()):
            if p.poll() is None and time.time() - res["t0"] <= m["timeout"]:
                continue
            if p.poll() is None:
                stop(p)
                res.update(status="error", exit="timeout")
            result_from_files(name, res)
            if res["exit"] == "timeout":
                res["output"] += f"\n[timed out after {m['timeout']:g} s and was stopped]"
            res["secs"] = round(time.time() - res["t0"], 2)
            if res["status"] == "ok" and key:
                os.makedirs(DONE, exist_ok=True)
                open(os.path.join(DONE, f"{name}.{key}"), "w").close()
            clear(name)
            del active[name]
            status[name] = res["status"]
            results.append(res)
        if todo and not active and not any(
                all(status.get(d) == "ok" for d in m["after"] if d in names) for _, m, _ in todo):
            for name, m, key in todo:      # waits on something that can't finish ok (a loop, or a missing item)
                results.append(skipped(name, "warn", "not run: its 'after:' items can't all finish ok"))
            todo = []
        if active:
            time.sleep(0.05)
    order = {n: i for i, n in enumerate(names)}
    results.sort(key=lambda r: order.get(r["item"], -1))
    return results

def log(results, source):
    if LEVEL == "off":
        return None
    keep = results if LEVEL == "all" else [r for r in results if r["status"] != "ok"]
    if not keep:
        return None
    t = now()
    month = os.path.join(LOG_DIR, f"{t:%Y-%m}")
    os.makedirs(month, exist_ok=True)
    path = os.path.join(month, f"{t:%Y%m%d}_{AGENT}_{re.sub(r'[^A-Za-z0-9._-]+', '-', SESSION).lower()}_StartUp.log")
    text = ""
    for r in keep:
        text += (f"\nTime: {t.isoformat(timespec='seconds')}\nSource: {source}\nItem: {r['item']}\n"
                 f"Status: {r['status']} (exit {'not run' if r['exit'] is None else r['exit']}, {r['secs']} s)\nCommand: {r['command']}\n"
                 f"Output: {r['output']}\n")
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
    try:
        os.write(fd, text.encode("utf-8"))   # one write per run
    finally:
        os.close(fd)
    return path

def main():
    args = sys.argv[1:]
    hook = "--hook" in args
    if "--list" in args:
        for n in items():
            p = os.path.join(ITEMS, n)
            m = meta(p)
            print(f"{n}  timeout {m['timeout']:g} s" + (f"  after {', '.join(m['after'])}" if m["after"] else "")
                  + (f"  once per {m['once']}" if m["once"] else "") + (f"  NOT RUN: {unsafe(p)}" if unsafe(p) else ""))
        return 0
    ev, stdin_text, h, n = {}, "", None, None
    if hook:
        stdin_text = sys.stdin.read()
        h = harness.load(SETTINGS_DIR)
        try:
            raw = harness.read_payload(stdin_text or "{}", h)
        except ValueError:
            raw = {}
        try:
            n = harness.to_neutral(raw, h, SETTINGS_DIR) if raw else None
        except Exception:
            n = None
        if raw and not n:
            harness.note_unmapped(RUNS, raw, h)
        ev = n or {}
        global DETACH
        DETACH = bool(harness.caps(h).get("detached_processes", True))
    source = ev.get("source") or (args[args.index("--source") + 1] if "--source" in args else "manual")
    results = run_all(stdin_text, source, ev.get("session") or os.environ.get("STARTUP_SESSION_ID", ""))
    logpath = log(results, source)
    notes, context, watch = [], [], []
    for r in results:
        for line in r.get("stdout", "").splitlines():
            if line.startswith("NOTIFY:"):
                notes.append(f"{r['item']}: {line[7:].strip()}")
            elif line.startswith("CONTEXT:"):
                context.append(f"{r['item']}: {line[8:].strip()}")
            elif line.startswith("WATCHPATH:"):
                watch.append(line[10:].strip())
    errs = [r for r in results if r["status"] == "error"]
    warns = [r for r in results if r["status"] == "warn"]
    shown = errs + (warns if NOTIFY == "warn" else []) if NOTIFY != "off" else []
    if shown:
        detail = "; ".join(f"{r['item']} ({r['status']}, exit {'not run' if r['exit'] is None else r['exit']})" for r in shown)
        notes.insert(0, f"{len(shown)} startup item(s) need attention: {detail}." + (f" Log: {logpath}" if logpath else ""))
    if hook:
        if n:
            harness.emit(harness.reply({"action": "notify" if notes or context else "none",
                                        "user": "\n".join(notes)[:9500],      # Claude Code caps these at 10,000 characters
                                        "agent": "\n".join(context)[:9500], "watch_paths": watch}, h, n, SETTINGS_DIR))
        return 0                                                  # never block the session
    print(f"session-startup: {len(results)} item(s), {len(errs)} error(s), {len(warns)} warning(s)"
          + (f"; log {logpath}" if logpath and (errs or warns) else ""))
    for n in notes:
        print("NOTIFY: " + n)
    for c in context:
        print("CONTEXT: " + c)
    return 2 if errs else (1 if warns else 0)

if __name__ == "__main__":
    sys.exit(main())
```
