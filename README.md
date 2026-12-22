# Paper Trail

A paper trail for agents. Paper Trail records what your agent did, so you can check its work, see what changed and roll a file back. It has five skills. Each one works on its own, and they work better together.

- **tool-log:** logs every tool call, with the exact command and its full raw output, to daily files you can open. Each agent and thread gets its own file.
- **file-changelog:** stops an agent from writing over your edits with an out-of-date copy, and keeps a diff of every change so any version can be compared or reverted.
- **agent-browser-history:** records each page the agent's browser opens, where it came from and how it got there.
- **session-startup:** runs each skill's start-up tasks side by side, each with its own time limit, and reports only problems.
- **scheduled-backups:** backs up the logs and changelogs on a schedule, with secrets taken out unless you ask otherwise.

## Installing

In Claude Code 2.1.275 or later:

```
/plugin install paper-trail --marketplace SemicolonExpected/Paper-Trail
```

Enabling the plugin turns nothing on by itself. Every hook stays silent until you install its skill, which asks you your settings first (redaction, time zone, where logs go). Those settings are saved in an `AgentSettings/` folder outside the plugin, so updates never overwrite them.

Each skill's own README or SKILL.md explains it in more detail.

Needs Python 3. file-changelog uses git if you have it.
