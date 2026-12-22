#!/bin/bash
# timeout: 60
# once: day
# agent-browser-history's item for session-startup's startup.d: brings the query index up to date (new lines
# only; skipped where Python has no sqlite3), then writes the readable view of each finished day.
# At install, __ABH_SCRIPTS__ is replaced with the absolute path of AgentSettings/agent-browser-history/scripts.
python3 -I "__ABH_SCRIPTS__/abh_db.py" load --quiet || true
exec python3 -I "__ABH_SCRIPTS__/abh_view.py" --finished
