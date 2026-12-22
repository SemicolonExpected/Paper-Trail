---
name: scheduled-backups
description: ScheduledBackups. Backs up the user's logs, changelogs and other files on a schedule, in batches, each batch with its own settings, optional preprocessing steps and an append-only MANIFEST of what to back up. Secrets are taken out unless the user explicitly asks for unredacted backups. Use at install, when another skill needs its files backed up, or when the user asks to back up, schedule a backup or restore one.
---

# ScheduledBackups

Backs up what the user's skills produce (ToolLog's logs, FileChangelog's changelogs, anything else they name) on a schedule they choose, with one default way of backing up and as many batches as they like. A batch is one folder: what to back up, how often, where to, and whatever has to happen first.

Backups are a separate choice from logging. Text files are backed up with secrets (keys, tokens, passwords) taken out, unless the user explicitly asks for unredacted backups, for a batch or for all of them.

This skill stands alone and imports nothing from other skills. Other skills hand it work by creating a batch and appending paths to its MANIFEST.

## Needs

- **Python 3.9 or newer.** Required.
- **A destination**: a folder (a synced cloud folder, a mounted disk, a network share) for the default `copy` method, or the user's own backup command (rclone, restic, a cloud CLI, anything) for the `command` method.
- **bash**, for `.sh` preprocess and backup scripts. Optional.
- **session-startup**, or another way to run `backup_run.py --due` regularly (cron, Task Scheduler, launchd), set up only with the user's yes. Optional; without it, backups run when asked.
- **Not tested on Windows.**

## Install

Scripted, so the agent only spends words when it has to ask.

1. Put the scripts in `AgentSettings/scheduled-backups/scripts/`. Copy them from `scripts/` beside this file; if any is missing there, save it from `SCRIPTS.md` (see Scripts).
2. Run `backup_admin.py check`. It prints only what isn't ready, one line each:
   - `MISSING:` a dependency. Tell the user.
   - `ASK: BACKUP_DEFAULT_DEST: ...` where backups should go, asked only while it isn't set. If the user names a backup tool instead of a folder, set `BACKUP_DEFAULT_METHOD=command` and write `BACKUP_DEFAULT_COMMAND` for their tool (see Methods), and show them the command before the first run. Save answers with `backup_admin.py set KEY=VALUE`.
   - `TODO:` a step for the agent: `init`, or how backups get scheduled.
3. Run `backup_admin.py init`: writes `.env` with defaults for everything not set, creates `batches/`, adds a line to `AgentSettings/INDEX.md`, and registers the start item `50-scheduled-backups.sh` with session-startup if it's installed. Each happens once.
4. Without session-startup: ask the user whether to run `backup_run.py --due` from their scheduler, or at the start of each session, and set it up only with their yes.
5. Run `check` again. Nothing printed means ready.

Don't ask about redaction: backups are redacted. Only if the user explicitly asks for unredacted backups, set `BACKUP_REDACT=0` (all batches) or `REDACT=0` in one batch's `batch.env`, and tell them once that the backup will hold secrets in plain text.

The rest are defaults the agent mentions in a line and changes only on the user's word:

```
BACKUP_DEFAULT_METHOD=copy      # copy | command
BACKUP_DEFAULT_DEST=            # asked at install
BACKUP_DEFAULT_COMMAND=         # for the command method
BACKUP_DEFAULT_SCHEDULE=weekly  # daily | weekly | monthly | every <N>h | every <N>d | manual
BACKUP_DEFAULT_KEEP=8           # copy method: dated backups kept per batch
BACKUP_DEFAULT_VERIFY=1         # compare checksums after copying
BACKUP_REDACT=1
BACKUP_TZ=                      # IANA time zone; empty = the machine's
```

Also `BACKUP_LOG_DIR`, `AGENT_SETTINGS_DIR`, `AGENT_HOME`. Environment variables of the same name override `.env`.

## Where things go

```
AgentSettings/
  INDEX.md
  scheduled-backups/
    .env                        the defaults
    scripts/
    batches/
      file-changelog/           one folder per batch
        batch.env               this batch's settings; anything unset uses the defaults
        MANIFEST                what to back up, one path a line (append-only)
        preprocess.md           optional: steps for the agent before each backup
        scripts/                optional: a preprocess script, or this batch's own backup.sh
    .state/                     last runs, locks, staging (not for reading)
Logs/Backups/2026-12/20261208_backups.log
<destination>/<batch>/<yyyymmdd-hhmmss>/   one dated folder per backup (copy method)
```

## Batches

`backup_admin.py new-batch <name>` makes a batch folder with a `batch.env` of commented-out settings, an empty `MANIFEST`, a `preprocess.md.example` and a `scripts/` folder. Options:

- `--manifest <path>` also reads another skill's own MANIFEST (repeat it for several). This is how FileChangelog hands over its changelog folders: its installer runs `new-batch file-changelog --manifest AgentSettings/file-changelog/MANIFEST`, and every changelog folder it creates later is in the backup without anyone touching the batch.
- `--note <text>` a line saying what the batch is for.

`batch.env` takes the same settings as the defaults without `BACKUP_DEFAULT_` (`METHOD`, `DEST`, `COMMAND`, `SCHEDULE`, `KEEP`, `VERIFY`), plus `REDACT`, `PREPROCESS` (a script name in the batch's `scripts/`), `MANIFEST` (other manifests, separated by `:`) and `NOTE`.

## The MANIFEST

One path a line: a file, a folder (everything under it), or a glob (`~/notes/**/*.md`). `#` starts a comment. A line `raw: <path>` marks copies that can't be redacted, like FileChangelog's snapshot store of full file versions; those are backed up only when the batch is unredacted, and the run log says when they were left out.

It's append-only: `backup_admin.py add <batch> <path> [...]` adds lines without reading the file, and other skills append their own folders the same way. Nothing removes a line; a path that no longer exists is skipped with a warning, never an error. The agent never reads a MANIFEST in ordinary use, so a long one costs no tokens. Only the backup script reads it, and the agent opens it only when a backup fails and the log points there.

## Preprocessing

Some backups need something done first: export a database, flatten JSONL logs into plain text, close an app.

- **A script:** put it in the batch's `scripts/` and set `PREPROCESS=<name>`. It runs after the files are gathered into a staging folder and before they're sent, with `BACKUP_STAGING` (the staging folder) and `BACKUP_BATCH` in its environment, so it can change or add files there without touching the originals. If it fails, the backup doesn't go out, and the failure is reported.
- **Steps for the agent:** rename `preprocess.md.example` to `preprocess.md` and write the steps in it. The batch then waits for the agent: at session start it's named in a `CONTEXT:` line, and when the agent has done the steps it runs `backup_run.py --batch <name> --preprocessed`. Keep these for things only an agent can do, since they cost tokens each time; anything a script can do belongs in a script.

## Methods

- **copy** (default): gathers the files into staging (redacted unless the batch says otherwise), runs the preprocess script, copies staging to `<dest>/<batch>/<yyyymmdd-hhmmss>/`, checks every file's checksum against staging, and keeps the newest `KEEP` dated folders. The folder layout mirrors the files' full paths, so a restore is a copy back.
- **command**: gathers and preprocesses the same way, then runs the batch's `COMMAND` (or its `scripts/backup.sh`) with `BACKUP_STAGING`, `BACKUP_BATCH`, `BACKUP_DEST` and `BACKUP_STAMP` in its environment. For example `rclone copy "$BACKUP_STAGING" "remote:Backups/$BACKUP_BATCH/$BACKUP_STAMP"`. Write the command for the user's own tool, show it to them, and use it only with their yes, since it sends their files somewhere.

**Binary files and the copy route.** This skill's own scripts copy byte for byte. A method that goes through a connector that only writes text, such as some GitHub connectors, can't carry a binary file, such as a database or an image, without rewriting it, which breaks it. The skills with a database test this with their `copy-check` and leave the database out when it fails. When you set up a method, tell the user if it can't carry binary files. **GitHub:** if the backup goes to GitHub through a connector that can only write text, and git is installed here, name git to the user as an option, with its tradeoff: git copies binaries properly, but its writes skip the approval prompts the connector asks before each write. Switch only if the user chooses it, then run the check again through git. Never switch on your own. Without that choice, the databases are rebuilt from their data files, which are text and are backed up.

Credentials for a backup tool belong in that tool's own configuration, never in `batch.env` or `.env`, which may sit in a synced folder.

## Running

```
backup_run.py --due              every batch whose schedule says it's due
backup_run.py --batch <name>     one batch now (add --preprocessed after doing its preprocess.md)
backup_run.py --all              every batch now
backup_run.py --dry-run ...      list what would be copied; change nothing
backup_admin.py list             batches with method, schedule, last run and whether they're due
```

A batch is due when its schedule's time has passed since its last good run. After a failure it isn't retried for an hour, so a broken backup doesn't rerun at every session start. Only one run of a batch at a time; a second is skipped. Exit 0 all ok, 1 warnings, 2 a batch failed.

**At session start** the start item runs `backup_run.py --start`, after FileChangelog's check (`# after: 40-file-changelog.sh`). It reports failures from earlier runs to the user once each (`NOTIFY:`), names batches waiting on the agent (`CONTEXT:`), and starts due batches in the background, detached, so a long backup never holds up the session or the other start items.

**Restoring:** on the user's word only. For the copy method, find the dated folder and copy files back to their paths (the folder layout mirrors them). Secrets that were taken out aren't in the backup and have to come from their own source.

## Log

`Logs/Backups/YYYY-MM/yyyymmdd_backups.log`, one entry per batch run, in the same plain format as ToolLog and session-startup:

```
Time: 2026-12-08T12:05:09-05:00
Batch: file-changelog
Status: warn
Destination: /Volumes/Backup/file-changelog/20261208-120509
Output: 214 file(s), secrets taken out of 3, redacted | missing (skipped): /old/project/FileChanges | checksums match
```

## Working with the other skills

- **FileChangelog:** its installer creates the `file-changelog` batch reading its MANIFEST. Its snapshot store is a `raw:` line, left out of redacted backups.
- **ToolLog:** give it a batch with its `Logs/` folder in the MANIFEST, and a preprocess script that runs its flattener if the user wants plain-text copies. That change belongs to ToolLog.
- **session-startup:** the start item, as above.

## Limits

- Redaction catches common key and password formats, not every secret, and only in text files under 5 MB.
- The copy method makes full copies each time, not increments; `KEEP` bounds the space.
- The schedule is checked only when `--due` or `--start` runs, so with session-startup a backup happens at the first session start after it's due.
- A `copy` destination that's a synced folder is only as safe as that sync.

## Scripts

The scripts are in `scripts/` beside this file. If that folder is missing or a script in it is, for example because this SKILL.md was saved on its own, save them from `SCRIPTS.md` beside this file, which holds the text of every script. A SKILL.md saved without either can't be installed: get the whole skill folder.
