---
name: tool-log
description: ToolLog. Log every tool call (exact command and full raw output) to daily JSONL files the user can open, one file per agent per day, with a flattener to plain text. Each thread's files go in its own folder under the agent that started it. Use when the user asks for a tool or call log, or at install.
---

# ToolLog

Keep a record of every tool call, so the user can see exactly what was run and what came back, and tell a shell quirk from a tool problem. Logs are JSONL, one file per agent per day, and can be flattened to plain text.

**Where it fits.** Live logging is for agents running where the user can't open the agent's own logs, or where the machine gets wiped now and then: a cloud session, a sandbox, a VM. On the user's own machine, the agent's harness usually keeps its own tool logs already, and a nightly cron that compiles those into `toollog.db` costs less than logging every call as it happens. So when you aren't in a cloud, sandbox or VM, ask the user at install which they prefer, and set up only the one they pick.

## Install: ask the user first

Ask these once, at install, and remember the answers. Don't pick for them.

1. **Redaction.** Should secrets (tokens, keys, passwords) in commands and outputs be replaced with `[redacted]`? Off means the logs are never touched: every command and output is kept exactly as it was. On trades some accountability for safety. Set `TOOLLOG_REDACT=1` for on, `0` for off. Each entry records which was in effect. If they choose off, warn them once, plainly, before going on: secrets that a command or output contains are stored as plain text in the logs and every backup, so anyone who can open those files can use them, and a leaked key may have to be revoked. If they still choose off, respect it and don't raise it again: it's their call.
2. **Time zone** (IANA name, such as America/New_York), for file dates and local times. Set `TOOLLOG_TZ`.
3. **Retention.** How long daily files stay. Default: keep everything.
4. **Backup.** Only if the user wants one: see Backup.
5. **Export folder**, where `/tool-log export` puts its zip: the folder where the user opens files without asking you to send them. In a cloud session, on any agent, that's your own user-visible outputs folder (Claude Duet: `/mnt/project-files`; claude.ai: `/mnt/user-data/outputs`), not just any path you can write to; set it without asking. In a local session, use the default the user gives; if they give none, choose one and tell them where. Set `TOOLLOG_EXPORT_DIR`. Unset, exports go to the folder that holds `Logs`.

## Entry format

Each line of a log file is one JSON object:

| field | meaning |
|---|---|
| `v` | schema version (1) |
| `id` | the tool call's id, shared by its started and finished lines |
| `event` | `started`, `finished` or `failed` |
| `source` | `hook` (written automatically) or `manual` (typed by the agent, so check it against the transcript if it matters) |
| `ts_utc` | UTC time, used for sorting |
| `ts_local` | the user's local time with offset, for reading |
| `agent` | product, no spaces or dashes: `ClaudeDuet`, `ClaudeCode`, `ClaudeProject`, `ClaudeAI`, `ClaudeCowork`, or a non-Claude agent's own product name |
| `session` | the conversation space: channel, project or session name |
| `role` | `main` for the session the user talks to; `child`, `grandchild` and so on for sessions or helpers it starts |
| `sess_id` | empty for `main`; the writer's own session id otherwise |
| `tool`, `command` | the tool name, and the exact command line or tool name plus exact arguments |
| `output` | the raw, full output (`started` lines have none) |
| `output_file` | set instead of `output` when the output is over `TOOLLOG_MAX_INLINE` characters; the whole output is in that file |
| `redaction` | whether redaction was on |

Rules:
- Verbatim only. Never paraphrase, summarize or shorten a command or an output.
- Append only. Never edit a line once written. Handing a file to a parent only copies it; each line stays unchanged.
- Never log ToolLog's own writes (the hook skips any call that runs a `toollog_` script), so the log doesn't copy itself.
- Don't post calls in the chat, and don't say that calls are logged, unless the user asks for that.

## When the user asks to see calls

When the user asks to see what calls were made around a certain time or message, and you can't cheaply look them up in your own harness, point them to the file that most likely holds them: the day file for the date of the call (the date in the file name, in the user's time zone), from the agent that made the call. In a single-agent setup that's your own file. With several agents, it's the file of the agent that made the call; a thread's files are in `Logs/threads/<thread uid>/` of the agent that started it (a thread in its own environment keeps them there until it hands them over).

If you can't find the call they mean, work out with them why they can't see it, if it exists: for example, it was made under a different account or in a different session.

## Where the logs go

`Logs/` sits inside the folder where the user sees files the agent shares with them, with a folder per month:

```
Logs/2026-12/20261209_ClaudeDuet_example-channel.jsonl      this agent, one day
Logs/2026-12/outputs/                                       outputs too big to inline
Logs/threads/README.md                                      why thread folders are named by uid
Logs/threads/<thread uid>/2026-12/...                       a thread's own day files
Logs/threads/<thread uid>/threads/<its thread's uid>/...    that thread's own threads
```

- Name: `yyyymmdd_<Agent>_<session>.jsonl`. The date is in the user's time zone. `<session>` is lowercased, with spaces and slashes turned into hyphens.
- Every agent writes only in its own folder, so no two agents write the same file, and the folders form a family tree of the agents that use tools.
- Claude Code: `Logs/` in the project's working directory, or a path the user names.
- Claude Duet channel: `/mnt/project-files/Logs/`.
- claude.ai chat with file tools: `/mnt/user-data/outputs/Logs/`.
- Any other agent: at install, find where that agent saves files it shares with the user and put `Logs/` there. If you can't tell, ask the user once.
- When ToolLog is first set up, leave any existing log as it is and start the new layout the next day, unless the user says otherwise.

## Setup

Copy the scripts from `scripts/` beside this file into `Logs/scripts/` (or `~/.toollog/`); if any is missing there, save it from `SCRIPTS.md` (see Scripts). Set these environment variables for every writer, in the hook command or the agent's environment: `TOOLLOG_DIR` (the `Logs` folder; for a thread that shares your files, its folder in your `Logs/threads/`), `TOOLLOG_AGENT`, `TOOLLOG_SESSION`, `TOOLLOG_ROLE` (`main` unless this is a child or grandchild), `TOOLLOG_TZ`, `TOOLLOG_REDACT`, `TOOLLOG_EXPORT_DIR`, and optionally `TOOLLOG_MAX_INLINE` (default 1000000 characters).

**Installed from the Paper Trail plugin:** the plugin registers the hooks itself, through its gate, so skip "Agents with tool hooks" below. Instead, put the scripts in `AgentSettings/tool-log/scripts/` and write the variables above, one `KEY=value` a line, to `AgentSettings/tool-log/.env`. The hooks stay off until that file exists.

### Agents with tool hooks (Claude Code and compatible)

Register `toollog_hook.py` for the events before and after each call, merging with any hooks already there (Claude Code: `~/.claude/settings.json` or the project's `.claude/settings.json`):

```json
{
  "hooks": {
    "PreToolUse":         [{"matcher": "*", "hooks": [{"type": "command", "command": "python3 -I /path/to/Logs/scripts/toollog_hook.py"}]}],
    "PostToolUse":        [{"matcher": "*", "hooks": [{"type": "command", "command": "python3 -I /path/to/Logs/scripts/toollog_hook.py"}]}],
    "PostToolUseFailure": [{"matcher": "*", "hooks": [{"type": "command", "command": "python3 -I /path/to/Logs/scripts/toollog_hook.py"}]}]
  }
}
```

The `started` line means a call that was denied or hung still leaves a trace: a `started` with no `finished` or `failed`.

Self-test by piping in a fake event and checking that a line landed:

```
echo '{"hook_event_name":"PostToolUse","tool_name":"Bash","tool_use_id":"t1","tool_input":{"command":"echo selftest"},"tool_response":{"stdout":"selftest"}}' | python3 -I /path/to/Logs/scripts/toollog_hook.py
```

Hooks are usually read when a session starts. If real calls don't show up, tell the user it starts working from the next session, and log by hand until then.

These hooks match every tool, so the harness counts them as edit hooks. Some harnesses then refuse edits made by a route that skips them; claude.ai's artifact tool, for one, refuses a publish "with edits" whenever an edit hook is set. In a session with these hooks, change the file with the write tools first, then publish it whole.

A session's helpers and child sessions don't share its settings. Give each the same install with its own `TOOLLOG_ROLE` and folder, or have it log by hand; see Threads.

### Slash commands (Claude Code)

Where slash commands are enabled, install these so the user can see their logs without asking you. A `UserPromptExpansion` hook runs `toollog_cmd.py` when the user types one, and shows them the result; the command never reaches you.

| Command | Does |
| :- | :- |
| `/tool-log export [subfolder]`, `/export-tool-log [subfolder]` | Zips all logs, or one folder inside `Logs` (such as `2026-12` or `threads/<uid>`), into the export folder (see Install). Leaves out `scripts/` |
| `/tool-log tree`, `/logtree` | Shows `Logs` as a tree; each folder's log files are one line with their count and dates |
| `/tool-log help` | Lists these commands. Every command, and every script in `scripts/`, also takes `--help`, `-- help`, `—help` and `— help` |

Copy `commands/export-tool-log.md` and `commands/logtree.md` beside this file into `.claude/commands/` (or `~/.claude/commands/`), so they show in the `/` menu. `/tool-log` is this skill's own name, so its subcommands need no file. Then add the hook, with the same environment variables as the other hooks:

```json
"UserPromptExpansion": [{"matcher": "(^|:)(tool-log|export-tool-log|logtree)$", "hooks": [{"type": "command", "command": "python3 -I /path/to/Logs/scripts/toollog_cmd.py"}]}]
```

`/tool-log` with anything else, or alone, loads this skill as usual. If one of these commands reaches you anyway, the hook isn't installed: run `toollog_cmd.py export [subfolder]`, `tree` or `help` and show its output exactly as printed.

### Agents without hooks

After each tool call, pipe one JSON object to `toollog_append.py`: `{"command": ..., "output": ..., "event": "finished" or "failed", "id": ..., "sess_id": ...}`. This costs tokens, since the output is written twice; say so once if the user asks how it works.

### Non-Claude agents

Use your own pre-call and post-call hooks if you have them, mapping your event fields to `tool_name`, `tool_input`, `tool_response`, `tool_use_id`, `session_id` and `hook_event_name`, or log by hand. Put `Logs/` in your own shared-files folder.

## Threads

Every thread or helper an agent starts, single-use or not, gets its own folder in that agent's `Logs/threads/`, named by the thread's uid, with its daily files growing there. A thread keeps its own threads' folders inside its own folder, so the folders form a family tree of agents.

- **Starting a thread:** run `toollog_receive.py <thread uid>` to make its folder and `Logs/threads/README.md`, which says why folders are named by uid rather than title. Put the logging in the thread's starting instructions, so it doesn't depend on the thread having this skill installed: if it shares your files, it logs with `TOOLLOG_DIR` set to its folder; if it runs in its own environment, it hands its whole `Logs` folder back to you nightly or before its process ends, whichever comes first.
- **Thread in its own environment:** hand your whole `Logs` folder (day files, `outputs/` and your own `threads/`) to the agent that started you, nightly or before your process ends, whichever comes first, the same way you hand work back. Hand-off goes by the process ending, not by going idle. Handing the same file over again is fine.
- **Parent:** store what such a thread hands you with `toollog_receive.py <thread uid> <files or folder>`. It puts them in that thread's folder, keeping their layout. A file handed over again replaces the stored copy only when it is the same file grown; anything else is refused and left as it was.

## Reading

Run `jsonl2log.py <file or folder> [ext=log]` to flatten JSONL into plain text (Time, Role, Session, Event, Command, Output) next to each file. Folders are searched recursively. Use `ext=txt` or any other extension when the user's device won't open the default as text.

## Searching: grep or query

If another skill in this bundle already gave you this rule (tool-log and agent-browser-history each carry it), ignore what's redundant: the rule is the same, and each skill keeps its own database.

The JSONL is the record. `toollog_db.py` keeps a SQLite copy (`toollog.db`, beside the scripts folder, or `TOOLLOG_DB`) for questions that grep answers badly. Loading costs little: it reads only lines added since the last load, by each file's byte offset, and skips a line it already has, by its call id and event, so the same line found in two files doesn't count twice. Thread folders are loaded with the rest. Which to use is the agent's call; these are the defaults:

- **Grep the JSONL** to find a known string (a command, an error message, a call id), in today's files while they are still being written, or when the format is new to you.
- **Query** for counts, filters on fields (`tool`, `event`, `role`, `session`, `day`), ranges across days or months, and joins with another skill's database. Example: `toollog_db.py query "SELECT tool, count(*) FROM calls WHERE event = 'failed' AND day >= '2026-12-01' GROUP BY tool"`. The `calls` view gives one row per call, with its start time. `--attach NAME=PATH` opens another database read-only, for example agent-browser-history's `history.db` to put pages beside the calls that opened them. `toollog_db.py schema` lists the columns.

`query` always loads first, so the answer includes the latest whole lines; a line being written at that instant waits for the next load. The database can be deleted at any time and is rebuilt from the JSONL. Where Python has no `sqlite3`, the script says so and grep is the only way.

## Backup

Backups are a separate choice from redaction in the logs. Set one up only if the user asks for it.

Write a script that, on the interval they choose (default weekly), backs up every log file from that period, `outputs/` included, to the backup method they choose, and checks that the copies match (by checksum). Write it for this user's own tool and destination: it isn't part of this skill, so another agent installing ToolLog sets up its own.

Backups are redacted, whatever the logs' own setting: the script first makes redacted copies with `toollog_redact.py` and backs those up, so secrets don't leak to a backup by accident. The user can still read their own unredacted logs where they live. Back up unredacted files only if the user explicitly asks for that. Then warn them once, as for redaction, and respect their choice.

**Backing up the database.** `toollog.db` is backed up iff this agent can copy a file byte for byte, without rewriting it by hand. Don't assume either way: run `toollog_db.py copy-check`, copy the probe file it names the way your backups copy files, then run `toollog_db.py copy-check <the copy>`, which compares checksums. The result is kept in `AgentSettings/backup-copy-check.json` for every skill, so if another skill's check is already there, ignore this step.

- **Passed:** each load that adds lines refreshes `toollog.snapshot.db` through SQLite's own backup function, never a copy of the live file, and your backup script copies that snapshot. A database can't be redacted, so only unredacted backups include it.
- **Failed:** tell the user once that `toollog.db` stays out of backups and is rebuilt from the JSONL logs, which are backed up. **GitHub:** if the backup goes to GitHub through a connector that can only write text, and git is installed here, name git to the user as an option, with its tradeoff: git copies binaries properly, but its writes skip the approval prompts the connector asks before each write. Switch only if the user chooses it, then run the check again through git. Never switch on your own.

Either way, a missing `toollog.db` is refilled from the snapshot when there is one, then synced to the JSONL logs; with no snapshot it's rebuilt from the JSONL logs. `TOOLLOG_BACKUP_DB=yes|no` overrides the check; `auto` (the default) follows it. Add the snapshot to your backup script only when the check passed, and only for an unredacted backup.

## Retention

Delete daily files older than the retention the user set, only after a backup of them has been verified, if they have one.

## Scripts

The scripts are in `scripts/` beside this file, and the slash command files in `commands/`. If that folder is missing or a script in it is, for example because this SKILL.md was saved on its own, save them from `SCRIPTS.md` beside this file, which holds the text of every script. A SKILL.md saved without either can't be installed: get the whole skill folder.
