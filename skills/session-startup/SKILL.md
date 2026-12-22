---
name: session-startup
description: SessionStartUp. Runs everything the user set to happen when a session starts or resumes (merges, checks, syncs, backups) from one startup.d folder, all at once, each in its own process with its own time limit, so one that fails or hangs never stops or delays the rest. Reports only problems. Use when the user wants start-up tasks coordinated, or when installing a skill that has an on-start step.
---

# SessionStartUp

One place for everything that should happen when a session starts or resumes, like ToolLog's merge, FileChangelog's check or a scheduled backup, run with as few tokens as possible. Like the Windows Startup folder: each skill drops a numbered script into `startup.d`, and the runner starts them. Installing a start item means adding a file; removing it means deleting the file.

**They run side by side, not in a chain.** Each item is its own process with its own time limit, started at the same moment as the others. When one fails, hangs or trips a safety check, the others still run to the end, and their results are kept. Nothing is chained with `&&` or `;`, so one failure can't cancel the rest. If the agent's host kills the runner itself, the items it started keep going; the next run logs how they finished and doesn't start them again. Items that must wait for another say so with an `# after:` line, and work that should happen only once a day or a session says so with `# once:`, so a rerun never redoes it.

**Name.** The skill's name is `session-startup` (lowercase with hyphens); SessionStartUp is its display name. Claude Code's own hook event is `SessionStart`: this skill is what runs on that event.

This skill stands alone and imports nothing from other skills.

## Needs

- **Python 3.9 or newer.** Required.
- **bash**, for `.sh` items and for the small wrapper that records each item's exit status. Required for the runner on Linux and macOS.
- **Tool hooks**, in any harness the Harness section can describe. Optional. Without them, the agent runs `startup_run.py` once at the start of each session.
- **Not tested on Windows.** There, the owner and permission check on items is skipped.

## Install

Scripted, so the agent only spends words when it has to ask.

1. Put the scripts in `AgentSettings/session-startup/scripts/`. Copy them from `scripts/` beside this file; if any is missing there, save it from `SCRIPTS.md` (see Scripts).
2. Run `startup_install.py check`. It prints only what isn't ready, one line each:
   - `MISSING:` a dependency. Tell the user.
   - `ASK: START_AGGREGATOR: ...` only when it finds start-up steps the user already has (a SessionStart hook, start-up lines in CLAUDE.md or AGENTS.md, another start-up folder, `@reboot` cron lines). Show what it found, in a line or two, and ask:
     - **replace:** session-startup takes over. Move the old steps into `startup.d` where they're scripts, and remove the old hook or instruction only with the user's yes to each. Then `startup_install.py set-default session-startup`.
     - **alongside:** both run. Then ask how start items of skills installed later should be routed (`STARTUP_ROUTING`): always ask, by rules in `routing.conf`, or ask only when unsure.
     - **skip:** don't install.
   - `TODO:` a step for the agent: `set-default session-startup` when nothing else was found, `init`, and the hook.
3. Run `startup_install.py init`: creates `startup.d/`, writes `.env` with defaults for anything not set, writes a `routing.conf` template, and adds a line to `AgentSettings/INDEX.md`, once.
4. Harness: if `check` asks, describe the harness (see Harness) and run `python3 -I scripts/harness.py selftest`.
5. Hooks: show the user what `startup_install.py hook-json` prints, and add it to their settings only with their yes. It starts working from the next session.
6. Run `check` again. Nothing printed means ready.

The defaults are fine for most people, so the agent doesn't ask about them. Mention them in one line and change one only if the user says so (edit `.env`):

```
STARTUP_LOG_LEVEL=warn          # off | warn (errors and warnings, with their full output) | all
STARTUP_NOTIFY=errors           # errors | warn | off: what the user is told at session start
STARTUP_TIMEOUT=20              # seconds per item; an item can set its own
STARTUP_PARALLEL=8              # items running at the same time
STARTUP_ROUTING=ask_if_unsure   # always_ask | rules | ask_if_unsure
STARTUP_AGENT=ClaudeCode        # product, no spaces or dashes, for log names
STARTUP_TZ=                     # IANA time zone; empty = the machine's
```

Also: `STARTUP_SESSION` (the channel, project or session name, for log names), and the paths `STARTUP_DIR`, `STARTUP_LOG_DIR`, `STARTUP_SHARED_ENV`, `AGENT_SETTINGS_DIR`, `AGENT_HOME`. Environment variables of the same name override `.env`.

## Where things go

```
AgentSettings/
  INDEX.md                      one line per installed skill
  agent-startup.env             defaultStartAggregationSkill (shared; any skill may read it)
  session-startup/
    .env  routing.conf
    startup.d/                  the start items: 20-tool-log.sh, 40-file-changelog.sh, 50-scheduled-backups.sh ...
    scripts/
    .runs/  .done/              each item's output and exit status, and the once: markers (not for reading)
Logs/StartUp/2026-12/20261208_ClaudeCode_my-project_StartUp.log
```

`Logs/` sits beside `AgentSettings/` in the user's shared folder: in a Claude Duet channel `/mnt/project-files/`, in Claude Code the project folder or a folder the user names.

## defaultStartAggregationSkill

A key in `AgentSettings/agent-startup.env`, a small `KEY=value` file. It's data, not code, so any skill can read it without depending on this one.

Any skill with an on-start step, when installed:
- If `defaultStartAggregationSkill` names an aggregator, register the step there. For this one: `startup_install.py route <skill>` says where (an aggregator's name, or `ask`), then `startup_install.py register <file> <NN-name>`.
- If it's unset and the user has their own start-up setup, ask whether to use that or run separately.
- If there's no aggregator at all, run on its own as that skill describes.

## Start items

Files in `startup.d/` named `NN-name.ext`. The number is only a name now, not an order; use `# after:` for order.

- `.py` runs with `python3 -I`, `.sh` with `bash`, anything else only if executable. Names ending `.disabled`, `.off`, `.bak`, `.md`, `.txt` or `~` are skipped, so `startup_install.py unregister NN-name --disable` turns one off without deleting it.
- Header lines, in the first lines of the file:
  - `# timeout: 60` this item's own time limit. When it's up, the item and everything it started are stopped, and it counts as an error. The others aren't affected.
  - `# after: 40-file-changelog.sh` start only once these finished ok (comma-separated names). If one of them fails, this item isn't run, and that's logged as a warning. An `after:` name that isn't installed is ignored.
  - `# once: day` or `# once: session` run at most once a day (in `STARTUP_TZ`) or once a session. When it finishes ok, a marker is written; a rerun that day or session skips it. A failure leaves no marker, so the next run tries again.
- Items run automatically, so the runner refuses one that isn't owned by the user or that others can write to, and logs why. `register` copies items in with owner-only permissions.
- Each item gets the SessionStart event on stdin when there is one, and `STARTUP_SOURCE` (startup, resume, clear, compact, fork or manual), `STARTUP_SESSION_ID` and `STARTUP_ITEM` in its environment.
- Exit `0` is ok, `1` a warning, `2` or more an error. A stderr line starting `WARN:` or `ERROR:` raises the item to that level.
- Stdout lines starting `NOTIFY:` are passed to the user. `CONTEXT:` lines go to the agent; keep them rare and short, since they cost tokens. `WATCHPATH: <absolute path>` asks Claude Code to watch that file for FileChanged events. Anything else goes only to the log.

Example, ToolLog's merge as a start item:

```
#!/bin/bash
# timeout: 60
# once: day
python3 -I /path/to/AgentSettings/tool-log/scripts/toollog_merge.py >/dev/null
```

`startup_run.py --list` shows each item with its time limit, `after:` and `once:`, and any it would refuse.

**If the runner is killed.** Each item is started as its own process group, detached from the runner, and a small bash wrapper writes the item's exit status to a file when it ends. So if the agent's host stops the runner (or the whole tool call), the items keep running to the end. At the next start, the runner first collects those results and logs them as this run's; an item still running from before isn't started a second time, and one running far past its time limit is stopped and reported.

## Log

`Logs/StartUp/YYYY-MM/yyyymmdd_<Agent>_<session>_StartUp.log`, a file per day and per session, so two sessions on different machines never write to the same file. Each run is appended in one write. The format matches ToolLog's plain logs:

```
Time: 2026-12-08T12:05:01-05:00
Source: resume
Item: 40-fail.sh
Status: error (exit 3, 0.0 s)
Command: bash /path/to/AgentSettings/session-startup/startup.d/40-fail.sh
Output: boom: could not open db
```

With `warn` (the default), only items that warned or failed are logged, with their full output. With `off`, nothing is written.

## Telling the user

- **Claude Code.** Register the runner as a synchronous SessionStart hook (not `async`). When nothing needs attention it prints nothing, so a healthy start costs no tokens. When something does, it returns `systemMessage`, which Claude Code shows to the user directly, without the model writing it (Claude Code caps it at 10,000 characters; the runner keeps it shorter). `CONTEXT:` lines go in `additionalContext`, which the model reads, and `WATCHPATH:` lines in `watchPaths`. Per Claude Code's hooks documentation, an `async` hook's `systemMessage` is not shown, so keep it synchronous. The hook never blocks the session.
- **Agents with a scheduler but no hooks.** Run `startup_run.py` when a session resumes. It prints one summary line, then any `NOTIFY:` and `CONTEXT:` lines. Pass `NOTIFY:` lines to the user and say nothing when there are none.
- **Agents with neither** (for example Claude Duet). At install, ask whether they want the start-up check at the start of each session, and remember the answer. If yes, run `startup_run.py` once at session start: one tool call, which starts every item in parallel itself, and tell them only what it flags. If your agent can't run that one call, run each item as its own tool call, all in one parallel batch. Never chain them with `&&` or `;` in one command, because then one failure or one blocked command stops all the rest.

Exit codes for scripts and schedulers: 0 all ok, 1 a warning, 2 an error.

## Routing rules

Only when the user keeps more than one aggregator. `AgentSettings/session-startup/routing.conf`, one rule a line, first match wins: a skill-name glob, `=`, then an aggregator name or `ask`.

```
tool-log = session-startup
file-* = my-morning-setup
```

`startup_install.py route <skill>` applies them. With `always_ask` it always answers `ask`; with `rules`, a skill no rule covers goes to `defaultStartAggregationSkill`; with `ask_if_unsure`, it answers `ask` when more than one aggregator could take it, and the default when there's only one.

## Hook block

`startup_install.py hook-json` prints what to register. For Claude Code, with real paths:

```json
{
  "hooks": {
    "SessionStart": [{"hooks": [{"type": "command", "command": "python3 -I /path/to/AgentSettings/session-startup/scripts/startup_run.py --hook", "timeout": 300}]}]
  }
}
```

Leave out a matcher so it runs on every kind of start (startup, resume, clear, compact, fork). For another harness it names the event: `session_start`, with up to 300 seconds. Since items run side by side, the hook's timeout only needs to be longer than the slowest item plus the longest `after:` chain, not the sum of all. The runner's answer (problems for the user, `CONTEXT:` lines for the agent) goes out through the harness description's `notify` reply.

## Harness

The scripts never read a harness's own hook payloads. Each payload is turned into one neutral event first, by `scripts/harness.py`, from a description of the harness kept in `AgentSettings/agent-harness.json`. Every skill in the bundle reads that same file, so the first skill installed on a machine has it written and the others reuse it. `harness.py` is the same file in every skill.

**Who writes the description.** A capable model (about GPT-5 level or above) on a standard harness writes it itself, from what it knows of its own harness's hooks: capabilities, mapping and samples, as below. A weaker model, or an agent on a harness whose payloads it doesn't know well, uses a template instead:

- Claude Code: copy `scripts/harness_claude_code.json` to `AgentSettings/agent-harness.json`.
- A harness whose payloads a mapping can't describe (not JSON, several events in one payload, values that need working out): fill in `scripts/harness_adapter_template.py`, save it beside `agent-harness.json`, and put `"adapter": "<file name>"` in place of `"mapping"`.

A self-written description that fails the self-test twice is replaced by the template that fits.

**Self-test.** `python3 -I scripts/harness.py selftest` runs one sample payload per probe through the description and checks what comes out:

- `write`: about to write `/tmp/harness-probe/new.txt`.
- `edit`: has just edited `/tmp/harness-probe/a.txt`.
- `shell`: about to run `cat /tmp/harness-probe/a.txt`.
- `session_start`: a session starting.
- `patch`: about to apply one patch that edits `a.txt`, adds `b.txt` and deletes `c.txt` (all in `/tmp/harness-probe`). Needed only when the harness has a multi-file tool, such as an `apply_patch`.
- `browser`: has just opened `https://example.com/`. Needed only when the mapping lists browser tools.

Every sample uses the session id `probe-session`. The samples are written in the harness's own payload format; nothing is run or written in `/tmp/harness-probe`. The test also renders the deny and notify answers and checks they carry the text for the agent and for the user. A pass is recorded in `agent-harness.selftest.json`; every skill's install check asks again until it passes, and again after any change to the description. `harness.py show < payload.json` prints the neutral event for one payload, for checking by hand.

**Capabilities**, and what each changes:

- `hooks`: false means no hooks at all. Each skill then uses its by-hand steps, and the install checks stop asking for hooks.
- `can_block`: true when a hook can stop a tool call before it runs. Where it can't, file-changelog's guard warns instead of blocking.
- `session_ids`: `distinct` when a subagent's events carry ids that tell it apart from its parent (session plus `agent_id`), otherwise `shared`. With `distinct`, file-changelog keeps the "already read" mark per session, and one session's write makes the file stale for the others until they read it.
- `detached_processes`: false where the sandbox forbids new process groups. session-startup then runs each item in its own process without a group of its own, and stops just that process on a timeout.
- `user_messages`: true when a hook's answer can show text to the user.

**Mapping.** All fields are optional except `event_field` and `events`.

- `event_field`: where the event name is, as a dotted path (`hook_event_name`, `type`, `ctx.event`).
- `events`: harness event name to neutral event: `before_tool`, `after_tool`, `tool_failed`, `session_start`, `file_changed`.
- `fields`: neutral name to dotted path: `session`, `agent_id`, `tool`, `input`, `output`, `cwd`, `call_id`, `source`.
- `tools`: tool name (or `re:<regex>`) to what it is: `kind` (`write`, `edit`, `read`, `shell`, `browser`) and where its details sit inside `input`: `path` or `paths`, `patch` (patch text; both the `*** Update File:` envelope and unified or git diffs are read), `command`, `url`. A tool not listed has kind `other` and is ignored by these skills.
- `changed_path_field`: for `file_changed`, where the changed file's path is.
- `replies`: how to answer. Keys `deny`, `notify` and `none`, or `deny:before_tool` and the like for one event. Each has `stdout` (JSON or text), `stderr` and `exit`. In them, `{agent}` is the text for the agent, `{user}` the text for the user, `{event_raw}` the harness's own event name, and a value of exactly `"{watch_paths}"` becomes a list of files to watch. Empty values are left out.

A neutral event looks like this, and `harness.py` passes one through unchanged, so a harness or adapter may also send it directly:

```json
{"neutral": 1, "event": "before_tool", "event_raw": "PreToolUse", "session": "abc", "agent_id": "", "tool": "apply_patch",
 "kind": "edit", "files": [{"path": "/abs/a.txt", "op": "edit"}, {"path": "/abs/b.txt", "op": "add"}],
 "command": "", "url": "", "input": {}, "output": "", "cwd": "/abs", "call_id": "c1"}
```

**Payloads the description misses** are noted in the skill's `.state/unmapped.log`, by event name and top-level keys only, never their content. After the first session with hooks, look there: lines mean the description needs another event or tool.

## Limits

- `STARTUP_PARALLEL` caps how many run at once (8). With more items than that, the rest wait for a free place, still each with its own time limit.
- Items that change the same files should use `# after:` to take turns; the runner doesn't know which files an item touches.
- In Claude Code, hooks are read when a session starts: a new hook works from the next session.
- `detect` is a heuristic. It finds start-up wording in instruction files and hooks in the usual settings files, so confirm with the user before treating anything it finds as an aggregator.
- An item killed by the host's sandbox before its wrapper starts shows as an error with no output.

## Scripts

The scripts are in `scripts/` beside this file. If that folder is missing or a script in it is, for example because this SKILL.md was saved on its own, save them from `SCRIPTS.md` beside this file, which holds the text of every script. A SKILL.md saved without either can't be installed: get the whole skill folder.
