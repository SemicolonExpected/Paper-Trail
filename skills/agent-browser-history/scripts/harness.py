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
