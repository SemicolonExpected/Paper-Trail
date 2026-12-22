#!/usr/bin/env python3
"""Make redacted copies of ToolLog files for backup. The originals are never changed.
Usage: toollog_redact.py <source Logs folder or file> <destination folder>
Copies every .jsonl (command and output fields redacted) and every outputs/*.txt (redacted),
keeping the folder layout. Redaction here is always on, whatever TOOLLOG_REDACT says."""
import glob, json, os, re, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from toollog_common import SECRET_PATTERNS, wants_help
if wants_help(sys.argv[1:]):
    print(__doc__); sys.exit(0)

def red(t):
    if not isinstance(t, str):
        return t
    for p, r in SECRET_PATTERNS:
        t = re.sub(p, r, t)
    return t

src, dst = sys.argv[1], sys.argv[2]
root = src if os.path.isdir(src) else os.path.dirname(src)
files = sorted(glob.glob(os.path.join(src, "**", "*.jsonl"), recursive=True)
               + glob.glob(os.path.join(src, "**", "outputs", "*.txt"), recursive=True)) if os.path.isdir(src) else [src]
for path in files:
    out = os.path.join(dst, os.path.relpath(path, root))
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(path, encoding="utf-8") as f, open(out, "w", encoding="utf-8") as o:
        if path.endswith(".jsonl"):
            for line in f:
                if not line.strip():
                    continue
                r = json.loads(line)
                for k in ("command", "output"):
                    r[k] = red(r.get(k))
                r["backup_redacted"] = True
                o.write(json.dumps(r, ensure_ascii=False) + "\n")
        else:
            o.write(red(f.read()))
    print(out)
