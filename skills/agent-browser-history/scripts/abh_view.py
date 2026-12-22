#!/usr/bin/env python3
"""agent-browser-history readable views. Turns the JSONL history into a plain text file beside it:
  Pages in order:   14:03:22 example.com/docs | Example Docs
  Paths:            14:03:22 example.com | Example
                    → 14:05:10 example.com/docs | Example Docs          (opened from the page above)
                      → 14:06:41 example.com/docs/api | API reference
                    14:04:02 news.example.org | News                     (a new start: typed or pasted)
abh_view.py [FILE.jsonl | FOLDER ...]   default: the whole BrowserHistory folder
  --view log|tree|both   which views (default both)
  --ext EXT              extension of the view file (default BROWSERHISTORY_VIEW_EXT, txt)
  --stdout               print instead of writing files
  --finished             only days before today whose view is missing or older than the history"""
import argparse, datetime, json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import abh_common as abh

TAGS = {"back": "back", "forward": "forward", "new tab": "new tab"}

def load(path):
    out = []
    with open(path, encoding="utf-8") as f:
        for n, line in enumerate(f, 1):
            line = line.strip()
            if not line:
                continue
            try:
                out.append(json.loads(line))
            except ValueError:
                out.append({"bad": n})
    out.sort(key=lambda e: e.get("ts_utc", ""))
    return out

def hhmmss(e):
    t = e.get("ts_local", "")
    return t[11:19] if len(t) >= 19 else t

def site(url):
    return url.split("://", 1)[-1] if url else "(no address)"

def line(e):
    if "bad" in e:
        return f"(line {e['bad']} of the history could not be read)"
    s = f"{hhmmss(e)} {site(e.get('url', ''))} | {e.get('title') or '(no title)'}"
    v = e.get("via", "")
    if v == "redirect" and e.get("requested"):
        s += f" [redirected from {site(e['requested'])}]"
    elif v in TAGS:
        s += f" [{TAGS[v]}]"
    return s

def tree(entries):
    ids = {e["id"]: e for e in entries if "id" in e}
    kids = {}
    roots = []
    for e in entries:
        p = e.get("from_id")
        if p and p in ids and p != e.get("id"):
            kids.setdefault(p, []).append(e)
        else:
            roots.append(e)
    out = []
    def walk(e, depth, seen):
        pre = "" if depth == 0 else "  " * (depth - 1) + "→ "
        s = line(e)
        if depth == 0 and e.get("from_id") and e.get("from"):
            s += f" (opened from {site(e['from'])}, earlier)"
        out.append(pre + s)
        for k in kids.get(e.get("id"), []):
            if k.get("id") not in seen:
                walk(k, depth + 1, seen | {k.get("id")})
    for r in roots:
        walk(r, 0, {r.get("id")})
    return out

def render(path, view):
    es = load(path)
    first = next((e for e in es if "ts_local" in e), {})
    tz = first.get("ts_local", "")[19:] or "local time"
    head = os.path.basename(path).rsplit(".", 1)[0]
    parts = [f"{head}", f"Times are local ({tz}). {len(es)} pages."]
    if view in ("log", "both"):
        parts += ["", "Pages in order", ""] + [line(e) for e in es]
    if view in ("tree", "both"):
        parts += ["", "Paths (a page under another was opened from it)", ""] + tree(es)
    return "\n".join(parts) + "\n"

def files(args):
    paths = args or [abh.LOG_DIR]
    for p in paths:
        if os.path.isdir(p):
            for root, _, names in os.walk(p):
                for n in sorted(names):
                    if n.endswith(".jsonl"):
                        yield os.path.join(root, n)
        elif p.endswith(".jsonl"):
            yield p

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("paths", nargs="*"); ap.add_argument("--view", default="both", choices=["log", "tree", "both"])
    ap.add_argument("--ext", default=abh.EXT); ap.add_argument("--stdout", action="store_true")
    ap.add_argument("--finished", action="store_true")
    a = ap.parse_args()
    today = abh.now().strftime("%Y%m%d")
    n = 0
    for f in sorted(files(a.paths)):
        out = f[:-len(".jsonl")] + "." + a.ext.lstrip(".")
        if a.finished:
            if os.path.basename(f)[:8] >= today:
                continue
            if os.path.exists(out) and os.path.getmtime(out) >= os.path.getmtime(f):
                continue
        text = render(f, a.view)
        if a.stdout:
            sys.stdout.write(text + "\n")
        else:
            tmp = out + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                fh.write(text)
            os.replace(tmp, out)
            print(out)
        n += 1
    if not n and not a.finished:
        print("no browser history found", file=sys.stderr)
    return 0

if __name__ == "__main__":
    sys.exit(main())
