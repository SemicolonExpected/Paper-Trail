#!/usr/bin/env python3
"""Paper Trail hook gate.

Usage: gate.py <skill> <script> [args...]
Hook events arrive on stdin and are passed through unchanged.

Plugin hooks switch on the moment the plugin is enabled, but each skill only
starts once its own install has run and the user has answered its questions.
So this gate does nothing (prints nothing, exits 0) until the skill is
installed, which means AgentSettings/<skill>/.env exists.

Once installed:
- The skill runs from its installed copy in AgentSettings/<skill>/scripts/,
  never from the plugin folder, so settings and data stay out of the plugin
  and survive plugin updates.
- When the plugin's version changes, the plugin's scripts are copied over the
  installed scripts/ folder. Only scripts/ is touched: .env and every data file
  stay as they are.
- A .env left inside the plugin's skill folder is moved out to
  AgentSettings/<skill>/.env, but only if no .env is there yet. An existing one
  is never overwritten.

AgentSettings is found, in order: $AGENT_SETTINGS_DIR, then
$CLAUDE_PROJECT_DIR/AgentSettings, then ~/AgentSettings. If none exists, the
gate does nothing.

The gate never stops the agent: any error of its own exits 0 silently. Exit
codes and output from an installed skill's script are passed through as is.
"""
import json
import os
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # plugin root
SKILLS = ("tool-log", "file-changelog", "session-startup", "scheduled-backups", "agent-browser-history")


def settings_dir():
    cands = [os.environ.get("AGENT_SETTINGS_DIR", "")]
    if os.environ.get("CLAUDE_PROJECT_DIR"):
        cands.append(os.path.join(os.environ["CLAUDE_PROJECT_DIR"], "AgentSettings"))
    cands.append(os.path.expanduser("~/AgentSettings"))
    for c in cands:
        if c and os.path.isdir(c):
            return os.path.abspath(c)
    return None


def plugin_version():
    try:
        with open(os.path.join(ROOT, ".claude-plugin", "plugin.json"), encoding="utf-8") as f:
            return str(json.load(f).get("version", ""))
    except Exception:
        return ""


def read_env(path):
    vals = {}
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            vals[k.strip()] = v.strip().strip('"').strip("'")
    return vals


def move_env(skill, home):
    src = os.path.join(ROOT, "skills", skill, ".env")
    dst = os.path.join(home, skill, ".env")
    if os.path.isfile(src) and not os.path.exists(dst):
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.move(src, dst)


def refresh_scripts(skill, home):
    src = os.path.join(ROOT, "skills", skill, "scripts")
    dst = os.path.join(home, skill, "scripts")
    stamp = os.path.join(home, skill, ".plugin-version")
    ver = plugin_version()
    try:
        with open(stamp, encoding="utf-8") as f:
            have = f.read().strip()
    except OSError:
        have = None
    if have == ver and os.path.isdir(dst):
        return
    os.makedirs(dst, exist_ok=True)
    for name in os.listdir(src):
        s = os.path.join(src, name)
        if os.path.isfile(s):
            shutil.copy2(s, os.path.join(dst, name))
    with open(stamp, "w", encoding="utf-8") as f:
        f.write(ver + "\n")


def main():
    if len(sys.argv) < 3 or sys.argv[1] not in SKILLS:
        return 0
    skill, script, args = sys.argv[1], sys.argv[2], sys.argv[3:]
    try:
        home = settings_dir()
        if not home:
            return 0
        move_env(skill, home)
        env_file = os.path.join(home, skill, ".env")
        if not os.path.isfile(env_file):
            return 0  # not installed yet: do nothing
        refresh_scripts(skill, home)
        target = os.path.join(home, skill, "scripts", script)
        if not os.path.isfile(target):
            return 0
        env = dict(os.environ)
        env.setdefault("AGENT_SETTINGS_DIR", home)
        if skill == "tool-log":
            # tool-log reads its settings from the environment, so load its .env into it
            for k, v in read_env(env_file).items():
                env.setdefault(k, v)
            env.setdefault("TOOLLOG_DB", os.path.join(home, skill, "toollog.db"))
        stdin = sys.stdin.buffer.read() if not sys.stdin.isatty() else b""
    except Exception:
        return 0
    r = subprocess.run([sys.executable, "-I", target] + args, input=stdin, env=env,
                       stdout=sys.stdout.buffer, stderr=sys.stderr.buffer)
    return r.returncode


if __name__ == "__main__":
    sys.exit(main())
