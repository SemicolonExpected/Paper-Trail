# ToolLog, for humans

ToolLog keeps a record of every tool call your agent makes: the exact command and the full raw output. You can see what was actually run, and tell a shell quirk from a tool problem.

- **Where logs go:** a `Logs/` folder you can open, one JSONL file per agent per day. Each thread or child agent gets its own folder under the agent that started it.
- **Reading them:** `scripts/jsonl2log.py` turns any log into plain `Time / Command / Output` text. Use `ext=txt` if your phone won't open .jsonl or .log files.
- **Slash commands** (Claude Code): `/tool-log export`, `/tool-log tree`, `/tool-log help`.
- **At install the agent asks you:** whether to redact secrets (off keeps everything exactly as it was), your time zone, how long to keep files, whether you want backups, and where exports should go.
- **When to use it:** mainly for agents in a cloud, sandbox or VM, where you can't reach the agent's own logs or the machine gets wiped. On your own machine you can choose a nightly job that compiles the harness's own logs instead.

The agent's instructions are in SKILL.md. The scripts are in `scripts/`, and SCRIPTS.md holds their text in case the folder is missing.
