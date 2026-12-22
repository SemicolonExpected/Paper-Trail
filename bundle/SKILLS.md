# Paper Trail: what's inside

Five skills that each stand alone and work better together. `skills.json` holds the same list in a form scripts can read; `bundle_install.py scan` uses it to find skills you already have that may do the same jobs; the agent then compares what each one does, since names, descriptions and tags alone can mislead.

| Skill | What it does | Main scripts | Needs | Hooks on |
|---|---|---|---|---|
| tool-log (ToolLog) | Logs every tool call, exact command and full output, to daily JSONL; merges per day; flattens to text | `toollog_append.py` log by hand, `jsonl2log.py` flatten, `toollog_db.py` query index | Python 3 | every tool, after it runs |
| file-changelog (FileChangelog) | Stops writes over edits the agent hasn't read; logs a diff per change; keeps versions to revert | `fc_hook.py` hook, `fc_check.py` by hand, `fc_watch.py` watch list, `fc_start.py` start-up check | Python 3; git optional | write, edit, shell, read tools; before and after |
| session-startup (SessionStartUp) | Runs every skill's start item side by side with time limits; reports only problems | `startup_run.py` runner, `startup_install.py` items and routing | Python 3, bash | session start |
| scheduled-backups (ScheduledBackups) | Backs up skills' data in batches, each with a schedule, MANIFEST and preprocessing; redacted unless asked | `backup_run.py` run, `backup_admin.py` batches | Python 3, bash, a destination | none (schedule or start item) |
| agent-browser-history (AgentBrowserHistory) | Logs each page the agent's browser lands on, where it came from and how; daily views in order and as a path tree | `abh_hook.py` hook, `abh_log.py` by hand, `abh_view.py` views, `abh_db.py` query index | Python 3 | browser tools, after they run |

Each skill's scripts are in its `scripts/` folder, and their text is in `SCRIPTS.md` beside its SKILL.md, for when the folder is missing. SKILL.md itself only points to them, so the agent doesn't read the code each time it loads the skill. A SKILL.md saved on its own, for example on a claude.ai card, no longer carries its scripts: keep the whole folder together.

Shared pieces, each skill carrying its own copy so none imports another:

- `harness.py`: turns any harness's hook payloads into one neutral event, from `AgentSettings/agent-harness.json`, and answers in the harness's format. In file-changelog, session-startup and agent-browser-history.
- `harness_claude_code.json` and `harness_adapter_template.py`: the fallbacks when an agent's own harness description fails its self-test.
- Every skill has `<prefix>_install.py check | init | set | hook-json` (backups: `backup_admin.py`), a `MANIFEST` of what to back up, and one line in `AgentSettings/INDEX.md`.

Tests for each skill and for the bundle, and how to run them, are in [TESTING.md](TESTING.md).
