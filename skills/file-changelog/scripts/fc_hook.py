#!/usr/bin/env python3
"""file-changelog hook. Reads one hook payload on stdin, turns it into a neutral event (harness.py, using the
agent-harness.json the agent wrote at install), and answers in the harness's own format.
before_tool  write/edit  -> prewrite for every file the call touches (a patch can touch several): log changes made
                            since the last snapshot. If one changed outside this session and it hasn't read it since,
                            stop the call (GUARD=block, where the harness can block) or warn, and tell the user once.
before_tool  shell       -> check only the watched files the command names
after_tool / tool_failed -> agentwrite for write/edit files, shellwrite for a shell command's files
after_tool   read        -> this session's copy is current again (and log any change first)
session_start            -> merge finished days, check every watched file
file_changed             -> external (a harness's live file watching, if turned on)
Exits 0 unless the harness's own deny answer needs another code: a broken hook must never stop the agent.
Errors go to FileChanges/.state/errors.log."""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fc_common as fc
import harness

def watch_paths():
    return [s["path"] for s in fc.all_states() if not s.get("gone")]

def shell_record(tuid, sid):
    return os.path.join(fc.PENDING_DIR, f"shell-{fc.slug(tuid or sid or 'x')}.json")

def touched(n):
    out = []
    for f in n.get("files", []):
        out.append(f["path"])
        if f.get("to"):
            out.append(f["to"])
    return out

def decide(n, c):
    ev, kind = n["event"], n.get("kind")
    sid, tuid = n.get("session", ""), n.get("call_id") or ""
    who = harness.actor(n, c)
    paths = touched(n)
    if ev == "before_tool" and kind in ("write", "edit") and paths:
        deny, warn, tell = [], [], []
        for path in paths:
            fc.check(path, "prewrite", sid, tuid)
            st = fc.load_state(path)
            if fc.stale_for(st, who) and fc.GUARD != "off":
                agent, user = fc.stale_messages(path)
                if fc.take_notice(path):
                    tell.append(user)
                (deny if fc.GUARD == "block" and c.get("can_block") else warn).append(agent)
        if deny:                     # the call doesn't run, so nothing is pending
            return {"action": "deny", "agent": "\n\n".join(deny + warn), "user": "\n".join(tell)}
        for path in paths:
            fc.mark_pending(path)
        if warn:
            return {"action": "notify", "agent": "\n\n".join(warn), "user": "\n".join(tell)}
    elif ev == "before_tool" and kind == "shell":
        hits = fc.touched_by_command(n.get("command", ""), n.get("cwd", ""))
        if not hits:
            return None
        os.makedirs(fc.PENDING_DIR, exist_ok=True)
        with open(shell_record(tuid, sid), "w", encoding="utf-8") as f:
            json.dump(hits, f)
        stale = []
        for p in hits:
            fc.check(p, "before shell", sid, tuid, auto_watch=False)
            fc.mark_pending(p)
            if fc.stale_for(fc.load_state(p), who):
                stale.append(p)
        if stale and fc.BASH_GUARD != "off":       # a shell command may only read, so it is never stopped
            texts = [fc.stale_messages(p, for_shell=True) for p in stale]
            tell = [u for p, (_, u) in zip(stale, texts) if fc.take_notice(p)]
            return {"action": "notify", "agent": "\n\n".join(a for a, _ in texts), "user": "\n".join(tell)}
    elif ev in ("after_tool", "tool_failed") and kind in ("write", "edit") and paths:
        for path in paths:
            fc.check(path, "agentwrite", sid, tuid, actor=who)
            if ev == "after_tool":
                fc.mark_seen(path, who)       # the session's copy is what it just wrote
            fc.clear_pending(path)
    elif ev in ("after_tool", "tool_failed") and kind == "shell":
        rec = shell_record(tuid, sid)
        try:
            with open(rec, encoding="utf-8") as f:
                hits = json.load(f)
            os.remove(rec)
        except (OSError, ValueError):
            return None
        for p in hits:
            fc.check(p, "shellwrite", sid, tuid, auto_watch=False, actor=who)
            fc.clear_pending(p)
    elif ev == "after_tool" and kind == "read" and paths:
        for path in paths:
            if fc.load_state(path) is not None:
                fc.check(path, "read", sid, tuid, auto_watch=False)
                fc.mark_seen(path, who)
            elif fc.WATCH_ON_READ:
                fc.watch(path, "read", sid, tuid)
    elif ev == "session_start":
        import fc_merge
        fc_merge.merge()
        fc.check_all("sessionstart", sid)
        if fc.cfg("FILECHANGELOG_LIVE_WATCH", "0") == "1":
            return {"action": "none", "watch_paths": watch_paths()}
    elif ev == "file_changed":
        for fp in paths:
            if not fc.is_pending(fp):          # an agent write in progress is logged by its own hook
                fc.check(fp, "external", sid, auto_watch=False)
        return {"action": "none", "watch_paths": watch_paths()}
    return None

def main():
    code = 0
    try:
        h = harness.load(fc.SETTINGS_DIR)
        raw = harness.read_payload(sys.stdin.read(), h)
        n = harness.to_neutral(raw, h, fc.SETTINGS_DIR)
        if not n:
            harness.note_unmapped(fc.STATE, raw, h)
            return 0
        d = decide(n, harness.caps(h))
        if d:
            code = harness.emit(harness.reply(d, h, n, fc.SETTINGS_DIR))
    except Exception as e:
        try:
            fc.log_error(f"hook: {type(e).__name__}: {e}")
        except Exception:
            pass
        return 0
    return code

if __name__ == "__main__":
    sys.exit(main())
