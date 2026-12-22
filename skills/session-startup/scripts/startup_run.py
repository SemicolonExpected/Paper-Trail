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
