---
name: file-changelog
description: FileChangelog. Stops an agent from writing over the user's edits with an out-of-date copy, and keeps a changelog of every text file an agent touches (diffs before and after each write, checksums only for binaries), so any version can be compared or reverted. Use at install, or when the user asks to track, log, compare or revert file changes.
---

# FileChangelog

The main job: an agent often works from a copy of a file it read earlier. If the user edits the file in the meantime and the agent then writes its old copy back, the user's edits are gone. This skill notices that the file changed since the agent last saw it, keeps the user's version, stops (or warns) the agent before it writes, tells the agent to read the file again, and tells the user, calmly, what happened.

The bonus: a changelog of every watched text file, with a diff for each change and who made it (the agent, a shell command, or someone else), and every earlier version kept so any of them can be brought back. Binary files get checksum and size only, since a diff of bytes means nothing to a person.

This skill stands alone. It pairs with ToolLog (tool calls), session-startup (start-up items) and scheduled-backups (backups) but imports nothing from them.

## Needs

Read this to the user, or let them read it, before installing.

- **Python 3.9 or newer.** Required.
- **git.** Optional, recommended. With git, every version of every watched file is kept, compressed, in a hidden repository of its own (not the user's repositories). Without it, the last 5 versions of each file are kept (`FILECHANGELOG_GZIP_KEEP`). For files up to 64 KB (`FILECHANGELOG_DIFF_UNDER`), only the newest is a full compressed copy and the older ones are kept as diffs, so five versions with ordinary edits take about half the file's size. Bigger files keep a compressed full copy of each version, about a third to a half of the file each, so 2 to 3 times its size in all.
- **Tool hooks**, in any harness the Harness section can describe. Optional. With hooks, everything below happens by itself and costs no tokens. Without them, the agent runs `fc_check.py` before and after its writes, one short tool call each.
- **bash**, for the start item. Optional.
- **Disk space:** one compressed copy per version of each watched text file.
- **Not tested on Windows.**

## Install

Everything is scripted, so the agent only spends words when it has to ask something.

1. Put this skill's scripts in `AgentSettings/file-changelog/scripts/` (see Where things go). Copy them from `scripts/` beside this file; if any is missing there, save it from `SCRIPTS.md` (see Scripts).
2. Run `fc_install.py check`. It prints only what isn't ready, one line each, and nothing once all is set:
   - `MISSING:` a dependency. Tell the user in one line; git is optional.
   - `ASK: <SETTING>: <question>` a question for the user. Ask it in your own words, then save the answer with `fc_install.py set <SETTING>=<value>`. There are two:
     - `FILECHANGELOG_REDACT`: take secrets (keys, tokens, passwords) out of diffs? Asked only when it isn't set already. If the user already chose for ToolLog, the check reports `INHERIT:` instead and uses the same answer; mention that in a line. If they choose off, warn them once: secrets in watched files will be stored as plain text in the changelogs. Then respect it and don't raise it again.
     - `FILECHANGELOG_NOTIFY_DELETES`: when a watched file is deleted or renamed outside the agent, tell the user at the next session start (`startup`), or only log it and carry on (`silent`)? Either way nothing errors over a missing file.
   - `INHERIT:` a setting taken from another skill. Mention it.
   - `TODO:` a step for the agent. `init` does most of them.
3. Run `fc_install.py init`. It creates the folders, fills `.env` with defaults for the settings that aren't questions, writes `protocol.md` and `ignore.conf` templates, adds a line to `AgentSettings/INDEX.md`, registers the start item with session-startup if it's installed, and creates a backup batch if scheduled-backups is installed. Each happens once, so running it again is safe.
4. Harness: if `check` asks, describe the harness (see Harness) and run `python3 -I scripts/harness.py selftest`.
5. Hooks: show the user what `fc_install.py hook-json` prints and add it to their settings only with their yes, merged with any hooks already there. It starts working from the next session.
6. Run `fc_install.py check` again. Nothing printed means done.

## The stale-copy guard

A change to a watched file that the agent couldn't have made (found just before an agent write, before a shell command, when the agent reads it, at session start, or by live watching) is logged with its diff straight away, the user's version is saved, and the file is marked **stale** for the agent. Stale means the agent's copy may be out of date. It clears when the agent reads the file again, or writes it with its own write tool.

When the agent tries to write a stale file:

- **Agents with hooks** (`FILECHANGELOG_GUARD=block`, the default): the write is stopped. The agent is told the file changed, that the user's edits are preserved and logged (and where), to read the file again and make its change on top of the current version, and the user's protocol (below). The user is told once, in Claude Code's own message line, so it costs no tokens:
  > I noticed you made edits to notes.md. Don't worry, they were preserved. If you didn't make them, the changelog has the earlier version and I can revert it.

  With `warn`, the write goes ahead and the agent gets the same message alongside it. With `off`, changes are still logged but nothing is stopped.
- **Agents without hooks:** run `fc_check.py --before <path>` before each write. Exit 3 means the file is stale: the output says what happened, gives the user's protocol, and has a `TELL USER:` line the first time. Tell the user that line, in those words or close to them, then read the file again, then `fc_check.py --read <path>`, then write, then `fc_check.py --after <path>`.
- Either way, the diff of the outside change is in the changelog, so it can be reverted (see Versions and reverting).

**The user's protocol.** `AgentSettings/file-changelog/protocol.md` says what the agent should do when it finds the user changed a file it was working on. The default: read the file again and make the change on top of the current version, keep the user's edits unless they asked for them to be undone, and ask the user if the two conflict. The user can replace it with their own words; the agent receives it every time.

The wording of the user's message is `FILECHANGELOG_NOTICE` in `.env` (`{file}` is the file name).

## Shell commands

A shell command can write files without the write tools (`sed -i`, `>`, scripts), so before each shell command the hook looks for watched files that the command names: by full path, by path from the working folder, or by file name. Only those are checked, before and after, so a command that names no watched file costs one small lookup and nothing else. If a named file is stale, the agent is told (and the user, once) but the command isn't stopped, since it may only read the file. Turn the message off with `FILECHANGELOG_BASH_GUARD=off`.

A command that reaches a file without naming it (a wildcard, a variable, a script that opens it) isn't caught then; the change is logged at the next write, read or session start instead, as an outside change.

## Shortcuts the hook rules out

A harness may refuse an edit made by any route that bypasses the hook, because it would skip the changelog. For example, claude.ai's artifact tool refuses a publish "with edits" whenever an edit hook is set ("a hook is configured for file edits in this session, so a publish can't apply edits here"). In a session with this hook, change the file with the write tools first, then publish or upload it whole. Don't try the shortcut first: it fails and publishes nothing.

## When a change is logged

Each entry records the trigger that found it:

| trigger | when | counts as |
|---|---|---|
| `prewrite` | just before an agent write tool runs | outside change |
| `agentwrite` | just after an agent write tool | the agent's |
| `before shell` | before a shell command that names the file | outside change |
| `shellwrite` | after that command | the agent's (but it doesn't count as the agent having seen the result) |
| `read` | after the agent reads a watched file | outside change |
| `sessionstart` | at session start, for every watched file | outside change |
| `external` | live watching (Claude Code `FileChanged`) | outside change |
| `manual` | `fc_check.py` by hand | outside change |

And a kind: `watch started` (first touch, the baseline), `created`, `modified`, `deleted`, `recreated` or `renamed`. Outside changes carry a note saying so.

A file starts being watched the first time an agent writes it (or names it in `fc_watch.py add`). Reading alone doesn't start watching (`FILECHANGELOG_WATCH_ON_READ=0`), so no copies are kept of files nobody is changing. Turn it on to also guard files the agent has read but not yet written.

## Noise

A change isn't logged when, after taking out line endings, trailing spaces, trailing blank lines and ignored lines, the old and new text are the same. It doesn't mark the file stale either. The version is still saved.

Ignored lines are for lines that change on their own, like a "Last updated" date that rolls over. When the agent knows a line is like that, it adds a rule: `fc_watch.py ignore '<file glob>' '<regex>'`, which appends to `AgentSettings/file-changelog/ignore.conf`:

```
# glob :: regex
*README.md :: ^_Last updated: \d{4}-\d{2}-\d{2}_$
```

## Where things go

```
AgentSettings/                         one place for every skill's settings
  INDEX.md                             one line per installed skill: what it does, where its parts are, how to turn it off
  agent-startup.env                    defaultStartAggregationSkill, shared
  file-changelog/
    .env  protocol.md  ignore.conf     settings, the user's protocol, noise rules
    MANIFEST                           every changelog folder, for backups (append-only)
    scripts/                           the scripts (their text is in SCRIPTS.md)
FileChanges/.state/                    watch list, snapshot store, notices, errors.log (not for reading)
<folder of a watched file>/FileChanges/notes-md_3b81996c/2026-12/20261208_notes-md.md
```

- **Changelogs live beside the files they describe** (`FILECHANGELOG_LOCATION=beside`, the default), in a `FileChanges` folder in the same folder as the file. `central` puts them all in `<home>/FileChanges/` instead. Each changelog folder is appended to `MANIFEST` when it's created, so a backup can collect them all without searching; nothing ever reads `MANIFEST` except a backup.
- Folder: `<filename>-<extension>_<path hash>`. The 8-character hash of the full path keeps two `README.md` files apart. Characters other than letters, digits, `_` and `-` become `_`.
- Day file: `yyyymmdd_<filename>-<extension>.md`, in the user's time zone, in a folder per month. Each writer appends to its own `.w-<writer>.md` for the day (`main`, or the role and session id, as in ToolLog), so parallel writers on a synced folder never overwrite each other; finished days are merged into one file per day at session start.
- Diffs over `FILECHANGELOG_MAX_DIFF_LINES` lines go to a `diffs/` folder beside the day file.
- `<home>` is the folder that holds `AgentSettings/`: in a Claude Duet channel `/mnt/project-files/`, in Claude Code the project folder or a folder the user names, for other agents wherever they keep files they share with the user. Ask once if you can't tell.

## Entry format

Markdown, one entry per change, newest last. The comment line is for the merge script; the rest is for people.

````
<!-- fc:entry v=1 id=ad07560173a9 utc=2026-12-08T17:03:21.745+00:00 writer=main -->
## 12:03:21 -0500 · prewrite · modified

- File: `/home/me/project/notes.md`
- Tool call: `toolu_01ABC...`
- Note: changed outside the agent's tools since its last write or check, probably by the user; the earlier version is kept in the snapshot store
- Before: sha256 `46e2fea872062115`, 79 bytes
- After: sha256 `8ec81c51a7a2e6dc`, 102 bytes
- Lines: +1 −0
- Redaction: on

```diff
--- before/notes.md
+++ after/notes.md
@@ -3,3 +3,4 @@
 line two
+a line the user added
```
````

The diff fence is always longer than any run of backticks inside it. The entry id comes from the path, the checksums and the kind, so the same change logged by two writers merges into one entry.

## Versions and reverting

Every saved version of a watched text file can be listed and shown:

```
fc_watch.py history <path>        0 = the latest saved version, then older ones, with time and what saved it
fc_watch.py show <path> <n>       prints version n
```

To revert, on the user's word only: show the version, then write it back with the agent's own write tool, so the revert is logged like any other change. With git every version is kept; without it, the last `FILECHANGELOG_GZIP_KEEP`.

The store holds full, unredacted copies of watched files; that's what makes diffs and reverts possible. Tell the user once at install. In `MANIFEST` it's listed as `raw:`, so scheduled-backups leaves it out of redacted backups.

## Renames and deletes

When a watched file disappears, the script looks for a file with exactly the same content in the same folder and under `FILECHANGELOG_RENAME_SCAN` (default: the project folder). If it finds one, both changelogs get a `renamed` entry and watching moves to the new path. Otherwise it logs `deleted` and keeps the last version. A file that comes back is logged as `recreated`, with a diff. When the agent itself deleted or moved it, nothing more happens. When it happened outside the agent, the user hears about it at the next session start if `FILECHANGELOG_NOTIFY_DELETES=startup`, at most ten lines, once each; with `silent` it's only logged. A deleted file never causes an error later.

## Settings

`AgentSettings/file-changelog/.env`, one `KEY=value` a line, with a comment above each. Environment variables of the same name override it (that's how a child session sets its own role). `fc_install.py set KEY=value` changes one.

```
FILECHANGELOG_REDACT=1                # asked at install
FILECHANGELOG_NOTIFY_DELETES=startup  # asked at install: startup | silent
FILECHANGELOG_GUARD=block             # block | warn | off
FILECHANGELOG_BASH_GUARD=warn         # warn | off
FILECHANGELOG_LOCATION=beside         # beside | central
FILECHANGELOG_STORE=auto              # auto | git | gzip
FILECHANGELOG_WATCH_ON_READ=0
FILECHANGELOG_NOTIFY_ON_START=0       # 1: at session start, tell the user how many watched files changed
FILECHANGELOG_CONTEXT_ON_START=0      # 1: at session start, tell the agent which files changed outside it (tokens)
FILECHANGELOG_AGENT=ClaudeCode        # product, no spaces or dashes
FILECHANGELOG_TZ=America/New_York
```

Also: `FILECHANGELOG_NOTICE` (the user's message), `FILECHANGELOG_SESSION`, `FILECHANGELOG_ROLE`, `FILECHANGELOG_GZIP_KEEP` (5), `FILECHANGELOG_DIFF_UNDER` (65536 bytes), `FILECHANGELOG_MAX_DIFF_LINES` (400), `FILECHANGELOG_MAX_TEXT_BYTES` (2000000), `FILECHANGELOG_RENAME_SCAN` (folders, separated by `:`), `FILECHANGELOG_RENAME_SCAN_LIMIT` (20000 files), `FILECHANGELOG_PENDING_TTL` (300 seconds), `FILECHANGELOG_LIVE_WATCH` (0), and the paths `AGENT_SETTINGS_DIR`, `AGENT_HOME`, `FILECHANGELOG_DIR`, `FILECHANGELOG_STATE`.

## Hooks

`fc_install.py hook-json` prints what to register. For Claude Code it is the settings block, with real paths:

```json
{
  "hooks": {
    "PreToolUse":         [{"matcher": "Write|Edit|MultiEdit|NotebookEdit|Bash", "hooks": [{"type": "command", "command": "python3 -I /path/to/AgentSettings/file-changelog/scripts/fc_hook.py", "timeout": 30}]}],
    "PostToolUse":        [{"matcher": "Write|Edit|MultiEdit|NotebookEdit|Bash|Read", "hooks": [{"type": "command", "command": "python3 -I /path/to/AgentSettings/file-changelog/scripts/fc_hook.py", "timeout": 30}]}],
    "PostToolUseFailure": [{"matcher": "Write|Edit|MultiEdit|NotebookEdit|Bash", "hooks": [{"type": "command", "command": "python3 -I /path/to/AgentSettings/file-changelog/scripts/fc_hook.py", "timeout": 30}]}]
  }
}
```

Without session-startup it adds a `SessionStart` entry too. For another harness it names the neutral events to register the same command for: `before_tool` on write, edit and shell tools; `after_tool` on write, edit, shell and read tools; `tool_failed` where the harness has it; `session_start` without session-startup. Add the tools that write several files at once (an `apply_patch`) to the write and edit ones: every file in the patch is checked, and one stale file stops the whole call.

The hook prints nothing unless it has something to say, so it costs no tokens on ordinary calls; it never fails a tool call because of its own error (errors go to `FileChanges/.state/errors.log`). Its answers come from the description's `replies`: for Claude Code, `permissionDecision: "deny"` with the reason for the agent and `systemMessage` for the user. Hooks are read when a session starts.

Check by hand: pipe in a sample payload, then look at the changelog.

```
echo '{"hook_event_name":"PreToolUse","tool_name":"Write","tool_use_id":"t1","tool_input":{"file_path":"/tmp/fc-selftest.txt"},"session_id":"s"}' | python3 -I /path/to/fc_hook.py
python3 -I /path/to/fc_watch.py list
```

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

## Start-up check

At session start: merge finished days, check every watched file (so edits made between sessions are found and the files marked stale), and report queued deletes and renames. `fc_start.py` does it and prints only `NOTIFY:`, `CONTEXT:` and `WATCHPATH:` lines for a runner to pass on. With session-startup, `init` registers `40-file-changelog.sh`, which runs it. Without it, the SessionStart hook does it, or an agent with neither runs `fc_start.py` once at the start of each session if the user wants that.

## Working with the other skills

- **ToolLog:** a Write or Edit entry in the tool log can point to the changelog and the tool call id instead of carrying the whole file. That change belongs to ToolLog.
- **scheduled-backups:** `init` creates a batch named `file-changelog` that reads this skill's `MANIFEST`.
- **session-startup:** the start item, as above.

## Limits

- Where the harness's session ids are `shared`, the guard knows "changed since an agent last read or wrote it", not which session read it: one session's read clears the mark for all, and a subagent's write counts as its parent's. With `distinct` ids each session has its own mark.
- A shell command is only checked against watched files it names; wildcards and variables are missed until the next check.
- A rename is recognized only when the content is unchanged and the new path is in the same folder or under the scan folders.
- Redaction catches common key and password formats, not every secret.
- Notebook diffs are diffs of the notebook's JSON.

## Scripts

The scripts are in `scripts/` beside this file. If that folder is missing or a script in it is, for example because this SKILL.md was saved on its own, save them from `SCRIPTS.md` beside this file, which holds the text of every script. A SKILL.md saved without either can't be installed: get the whole skill folder.
