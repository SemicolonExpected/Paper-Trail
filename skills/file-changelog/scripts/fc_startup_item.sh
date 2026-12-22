#!/bin/bash
# timeout: 60
# file-changelog's item for session-startup's startup.d (or any runner that reads NOTIFY:/CONTEXT: lines).
# At install, __FC_SCRIPTS__ is replaced with the absolute path of AgentSettings/file-changelog/scripts.
exec python3 -I "__FC_SCRIPTS__/fc_start.py"
