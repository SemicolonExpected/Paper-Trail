#!/usr/bin/env python3
"""Flatten ToolLog JSONL files into plain-text logs.
Usage: jsonl2log.py <file|folder> [...] [ext=log]
Folders are searched recursively. Each X.jsonl becomes X.<ext> next to it."""
import glob, json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from toollog_common import wants_help
if wants_help(sys.argv[1:]):
    print(__doc__); sys.exit(0)

args = [a for a in sys.argv[1:] if not a.startswith("ext=")]
ext = next((a[4:] for a in sys.argv[1:] if a.startswith("ext=")), "log").lstrip(".")
files = []
for a in args or ["."]:
    files += sorted(glob.glob(os.path.join(a, "**", "*.jsonl"), recursive=True)) if os.path.isdir(a) else [a]

for path in files:
    base = os.path.dirname(os.path.abspath(path))
    out = os.path.splitext(path)[0] + "." + ext
    with open(path, encoding="utf-8") as f, open(out, "w", encoding="utf-8") as o:
        for line in f:
            if not line.strip():
                continue
            r = json.loads(line)
            output = r.get("output")
            if output is None and r.get("output_file"):
                output = f"[in {r['output_file']}]"
            o.write(f"Time: {r.get('ts_local', '')}\n")
            o.write(f"Role: {r.get('role', '')}\n")
            o.write(f"Session: {r.get('sess_id', '')}\n")
            o.write(f"Event: {r.get('event', '')} ({r.get('source', '')})\n")
            o.write(f"Command: {r.get('command', '')}\n")
            if r.get("event") != "started":
                o.write(f"Output: {output if output is not None else ''}\n")
            o.write("\n")
    print(out)
