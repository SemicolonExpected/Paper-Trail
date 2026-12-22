---
name: agent-browser-history
description: AgentBrowserHistory. Keeps a history of every page the agent's own browser lands on, with the page it came from and how it got there (typed, click, redirect, back, new tab), and writes daily readable views: pages in order, and the paths through them as an indented tree. Use at install, or when the user asks where the agent browsed or how it reached a page.
---

# AgentBrowserHistory

An agent's browser keeps no history the user can open. This skill writes one: one line per page the browser lands on, with the time, the address, the title, the page it came from and what moved it there. Each day also gets a plain text view the user can read on a phone:

```
Pages in order

14:03:22 example.com/ | Example Domain
14:05:10 example.com/docs | Docs
14:06:41 example.com/docs/api | API reference
14:07:02 example.com/docs | Docs [back]
14:08:15 news.example.org/home | News [redirected from news.example.org]

Paths (a page under another was opened from it)

14:03:22 example.com/ | Example Domain
→ 14:05:10 example.com/docs | Docs
  → 14:06:41 example.com/docs/api | API reference
  → 14:07:02 example.com/docs | Docs [back]
14:08:15 news.example.org/home | News [redirected from news.example.org]
```

A page typed or pasted in starts a new path; a click, a form, a key press, a new tab or a page that moved by itself hangs under the page before it. Redirects in between don't show, only where the browser landed.

This skill stands alone. It pairs with ToolLog (tool calls), session-startup (start-up items) and scheduled-backups (backups) but imports nothing from them.

## Needs

- **Python 3.9 or newer.** Required.
- **Tool hooks** on the browser tools. Optional. Without them, the agent runs `abh_log.py` after each call that changes the page.
- **bash**, for the start item. Optional.
- **Not tested on Windows.**

## Install

1. Put this skill's scripts in `AgentSettings/agent-browser-history/scripts/`. Copy them from `scripts/` beside this file; if any is missing there, save it from `SCRIPTS.md` (see Scripts).
2. Describe the harness if no other skill has (see Harness), and run `python3 -I scripts/harness.py selftest`.
3. Run `abh_install.py check`. It prints only what isn't ready, one line each, and nothing once all is set:
   - `MISSING:` a dependency.
   - `ASK: BROWSERHISTORY_REDACT: <question>`: drop the part of each address after `?` or `#` (where sign-in tokens and search terms live), and secrets in titles? If the user already chose for ToolLog, the check reports `INHERIT:` and uses the same answer; mention it in a line. If they choose off, warn them once that addresses will be stored whole, tokens included, then respect it. Save the answer with `abh_install.py set BROWSERHISTORY_REDACT=1` (or 0).
   - `TODO:` a step for the agent. `init` does most of them.
4. Run `abh_install.py init`: folders, `.env` defaults, the `MANIFEST`, a line in `AgentSettings/INDEX.md`, the start item with session-startup and a backup batch with scheduled-backups where they are installed. Safe to run again.
5. Hooks: show the user what `abh_install.py hook-json` prints and add it only with their yes. For Claude Code it is the settings block; for another harness it names the events to register.
6. Run `abh_install.py check` again. Nothing printed means done.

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

## What is logged

One JSON line per page, in `<home>/Logs/BrowserHistory/YYYY-MM/yyyymmdd_<Agent>_<session>_BrowserHistory.jsonl`, written in a single append so lines from tabs logging at once never mix:

```json
{"v": 1, "ts_utc": "2026-12-08T19:05:10.120+00:00", "ts_local": "2026-12-08 14:05:10-05:00", "url": "https://example.com/docs",
 "title": "Docs", "via": "click", "from": "https://example.com/", "from_id": "3f2a9c1b0d4e", "tool": "mcp__remote-browser__browser_click",
 "tab": "w1", "session": "session", "session_id": "abc", "agent": "ClaudeCode", "role": "main", "redaction": true, "id": "8c1d2e3f4a5b"}
```

- `via`: `typed` (sent to an address), `redirect` (sent to one address, landed on another; `requested` holds where it was sent), `click`, `form`, `key`, `back`, `forward`, `new tab`, `page` (the page moved by itself, seen by a look such as a snapshot) or `other`.
- `from` and `from_id`: the page it was reached from. The first page in a new tab comes from the newest page in any other tab of the session.
- A line is written only when the tab is on a new page, so snapshots and screenshots of the same page add nothing.

The address and title come from the tool's output: a `Page URL:` and `Page Title:` line (Playwright-style tools, including the remote browser this was tested on), a `URL:` line, or JSON `url`/`title`. A snapshot's own link lines are never taken for the page. When the output names no address, a navigate call logs where it was sent.

## Readable views

`abh_view.py` writes the view beside each history file, as `.txt` (`BROWSERHISTORY_VIEW_EXT`), because phones open `.txt` as text. `--view log|tree|both`, `--ext`, `--stdout`, and `--finished` (only finished days whose view is missing or older than the history). The start item `30-agent-browser-history.sh` runs it with `--finished` once a day.

## Searching: grep or query

If another skill in this bundle already gave you this rule (tool-log and agent-browser-history each carry it), ignore what's redundant: the rule is the same, and each skill keeps its own database.

The JSONL is the record. `abh_db.py` keeps a SQLite copy beside the settings (`history.db`) for questions that grep answers badly. Loading costs little: it reads only lines added since the last load, by each file's byte offset, and skips a line it already has, by its id. Which to use is the agent's call; these are the defaults:

- **Grep the JSONL** to find a known string (an address, a title, an id), in today's file while it is still being written, or when the format is new to you.
- **Query** for counts, filters on fields (`via`, `host`, `session`, `day`), ranges across days or months, and joins with another skill's database: `abh_db.py query "SELECT host, count(*) FROM pages WHERE day >= '2026-12-01' GROUP BY host ORDER BY 2 DESC"`. `--attach NAME=PATH` opens another database read-only for a join, such as tool-log's calls. `abh_db.py schema` lists the columns.

`query` always loads first, so the answer includes the latest whole lines; a line being written that instant waits for the next load. The start item also loads once a day. The database can be deleted at any time and is rebuilt from the JSONL. Where Python has no `sqlite3`, `abh_db.py` says so and grep is the only way.

**Backing up the database.** `history.db` is backed up iff this agent can copy a file byte for byte, without rewriting it by hand. Don't assume either way: run `abh_db.py copy-check`, copy the probe file it names the way your backups copy files, then run `abh_db.py copy-check <the copy>`, which compares checksums. The result is kept in `AgentSettings/backup-copy-check.json` for every skill, so if another skill's check is already there, ignore this step.

- **Passed:** each change refreshes `history.snapshot.db` through SQLite's own backup function, never a copy of the live file, and the MANIFEST takes it as a `raw:` line. A database can't be redacted, so only unredacted backups include it.
- **Failed:** tell the user once that `history.db` stays out of backups and is rebuilt from the JSONL history, which is backed up. **GitHub:** if the backup goes to GitHub through a connector that can only write text, and git is installed here, name git to the user as an option, with its tradeoff: git copies binaries properly, but its writes skip the approval prompts the connector asks before each write. Switch only if the user chooses it, then run the check again through git. Never switch on your own.

Either way, a missing `history.db` is refilled from the snapshot when there is one, then synced to the JSONL history; with no snapshot it's rebuilt from the JSONL history. `BROWSERHISTORY_BACKUP_DB=yes|no` overrides the check; `auto` (the default) follows it.

## By hand (no hooks)

```
abh_log.py --url https://example.com/docs --title "Docs" --via click --tab w1
abh_log.py --tool browser_click --tab w1 < tool_output.txt     # reads the address and title from the output
```

It prints the logged line, or `unchanged` when the tab was already on that page.

## Settings

In `AgentSettings/agent-browser-history/.env`; environment variables with the same names override them.

- `BROWSERHISTORY_REDACT` (1): drop `?query`, `#fragment` and `user:password@` from addresses and known secret formats from titles.
- `BROWSERHISTORY_AGENT` (ClaudeCode), `BROWSERHISTORY_SESSION` (session): used in file names.
- `BROWSERHISTORY_TZ` (the machine's): IANA time zone for times.
- `BROWSERHISTORY_VIEW_EXT` (txt).
- `BROWSERHISTORY_OFF` (0): 1 stops logging without removing the hook.
- `BROWSERHISTORY_BACKUP_DB` (auto): whether `history.db` is backed up as a snapshot; `auto` follows the copy check (see Searching).
- `BROWSERHISTORY_DIR`, `AGENT_SETTINGS_DIR`, `AGENT_HOME`: other places for the data and settings.

## Hooks

`abh_install.py hook-json` prints, for Claude Code:

```json
{"hooks": {"PostToolUse": [{"matcher": "mcp__.*browser.*|mcp__claude-in-chrome__.*|mcp__playwright__.*",
  "hooks": [{"type": "command", "command": "python3 -I /path/to/AgentSettings/agent-browser-history/scripts/abh_hook.py", "timeout": 10}]}]}}
```

The matcher is a guess at the usual browser tool names; add the names of other browser tools the agent has. The hook prints nothing, always exits 0, and puts its own errors in `.state/errors.log`.

## Working with the other skills

- **ToolLog:** the redaction choice is shared at install. The tool log still records every browser call; this history is the readable trail of pages.
- **session-startup:** the daily view, as above.
- **scheduled-backups:** `init` creates a batch named `agent-browser-history` that reads this skill's `MANIFEST`.

## Limits

- Tested with the remote browser's output format and a made-up harness. Claude in Chrome's output format is unknown here, so its pages may need a different pattern.
- A page that changes without any tool call (a timed redirect) shows only at the next call, as `via: page`.
- Which link was clicked isn't recorded, only the page it led to.
- A redirect chain shows only its first and last address.
- The query index is checked by test: loading only new lines, skipping repeats, a half-written last line, a file cut short, and a join with another database.

## Scripts

The scripts are in `scripts/` beside this file. If that folder is missing or a script in it is, for example because this SKILL.md was saved on its own, save them from `SCRIPTS.md` beside this file, which holds the text of every script. A SKILL.md saved without either can't be installed: get the whole skill folder.
