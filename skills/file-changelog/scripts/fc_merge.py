#!/usr/bin/env python3
"""Merge each finished day's per-writer changelog files into one file per day, sorted by time,
dropping entries two writers both logged (same entry id). Entries are copied unchanged.
Idempotent; never touches today's files unless --include-today (then nothing is removed)."""
import glob, os, re, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fc_common as fc

HEAD = re.compile(r"^<!-- fc:entry v=\d+ id=(\w+) utc=(\S+) writer=\S+ -->$", re.M)

def entries(text):
    starts = [m.start() for m in HEAD.finditer(text)]
    for i, s in enumerate(starts):
        chunk = text[s: starts[i + 1] if i + 1 < len(starts) else len(text)].rstrip("\n") + "\n\n"
        m = HEAD.match(chunk)
        yield m.group(1), m.group(2), chunk

def merge(include_today=False):
    today = f"{fc.now():%Y%m%d}"
    shard = re.compile(r"^(\d{8})_(.+)\.w-([\w\-]+)\.md$")   # this writer's file: <day>_<name>.w-<writer>.md
    groups = {}
    folders = set(glob.glob(os.path.join(fc.ROOT, "*"))) | {fc.log_folder(s["path"]) for s in fc.all_states()}
    files = [f for d in sorted(folders) if os.path.isdir(d) and os.path.abspath(d) != fc.STATE
             for f in glob.glob(os.path.join(d, "*", "*.md"))]
    for path in files:
        m = shard.match(os.path.basename(path))
        if m and (m.group(1) < today or include_today):
            groups.setdefault((os.path.dirname(path), m.group(1), m.group(2)), []).append(path)
    done = []
    for (month, day, name), shards in sorted(groups.items()):
        merged = os.path.join(month, f"{day}_{name}.md")
        seen, rows = set(), []
        srcs = ([merged] if os.path.exists(merged) else []) + sorted(shards)
        for p in srcs:
            with open(p, encoding="utf-8") as f:
                for eid, utc, chunk in entries(f.read()):
                    if eid not in seen:
                        seen.add(eid); rows.append((utc, chunk))
        rows.sort(key=lambda r: r[0])
        title = f"# Changes to {name} on {day[:4]}-{day[4:6]}-{day[6:]}\n\n"
        tmp = merged + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(title + "".join(c for _, c in rows))
        os.replace(tmp, merged)
        if day < today:
            for s in shards:
                os.remove(s)
        done.append(f"{merged}: {len(rows)} entries from {len(shards)} file(s)")
    return done

if __name__ == "__main__":
    for line in merge("--include-today" in sys.argv):
        print(line)
