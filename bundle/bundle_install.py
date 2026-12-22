#!/usr/bin/env python3
"""Bundle-level install steps, before any skill's own install.
bundle_install.py scan [--dir DIR ...] [--also FILE]
    Lists skills already installed that may do the same jobs as this bundle's skills. It reads the name and
    description of every SKILL.md it finds (Claude Code's and other agents' usual folders, plus --dir), and of
    the skills listed in FILE (one "name: description" per line: the agent's own skill list, for skills it has
    that aren't on disk). For each of this bundle's skills it prints candidates as
      OVERLAP? <ours> ~ <theirs> [<where>]: <matched functions and words>
      <their description, or the start of their SKILL.md when the description is short>
      tags (hint only): ...
    The match is on words only, so it finds candidates, not overlaps. Skills in one category can do very
    different jobs, many skills have only a short description, and not all of them use tags. So the agent
    compares what each skill does, function by function, from the descriptions (and the SKILL.md when the
    description is short), treats tags as a hint that never counts alone, and asks the user only about real
    overlaps.
    Exit 0 = nothing found, 10 = candidates to look at.
bundle_install.py record <ours> skip|install [--default NAME] [--fallback NAME] [--when TEXT] [--overlaps NAME ...]
    Saves the user's choice in <AgentSettings>/skill-choices.json (one entry per skill of ours, replaced on change).
bundle_install.py show     prints the saved choices
bundle_install.py pending  prints this bundle's skills with no saved choice yet (exit 10 if any)"""
import datetime, glob, json, os, re, sys

HERE = os.path.dirname(os.path.abspath(__file__))
MANIFEST = os.path.join(HERE, "skills.json")
SETTINGS = os.path.abspath(os.environ.get("AGENT_SETTINGS_DIR") or os.path.join(os.path.expanduser("~"), "AgentSettings"))
CHOICES = os.path.join(SETTINGS, "skill-choices.json")
# Where agents usually keep skills (a guess for agents other than Claude Code).
DIRS = ["~/.claude/skills", "~/.claude/plugins", "{proj}/.claude/skills", "~/.agents/skills", "{proj}/.agents/skills",
        "~/.codex/skills", "~/.gemini/skills", "{proj}/skills"]

def manifest():
    with open(MANIFEST, encoding="utf-8") as f:
        return json.load(f)

SHORT = 120          # a description shorter than this gets the start of its SKILL.md read too
BODY = 2000          # how much of that SKILL.md body

def frontmatter(path):
    """name, description, tags (from tags: or keywords:, inline or as a list) and the start of the body."""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            head = f.read(8000)
    except OSError:
        return None
    m = re.match(r"^---\s*\n(.*?)\n---\s*\n?", head, re.S)
    if not m:
        return None
    meta, key = {"tags": []}, None
    for line in m.group(1).splitlines():
        li = re.match(r"^\s+-\s*(.+)$", line)
        if li and key in ("tags", "keywords"):
            meta["tags"].append(li.group(1).strip().strip('"').strip("'"))
            continue
        if ":" in line and not line.startswith(" "):
            k, v = line.split(":", 1)
            key, v = k.strip(), v.strip()
            if key in ("tags", "keywords"):
                meta["tags"] += [x.strip().strip('"').strip("'") for x in v.strip("[]").split(",") if x.strip()]
            else:
                meta[key] = v.strip('"').strip("'")
    meta["body"] = head[m.end():][:BODY]
    return meta if meta.get("name") else None

def others(extra_dirs, also):
    proj = os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()
    seen, out = set(), []
    for d in DIRS + list(extra_dirs):
        d = os.path.abspath(os.path.expanduser(d.replace("{proj}", proj)))
        if not os.path.isdir(d) or d.startswith(HERE + os.sep) or d == HERE:
            continue
        for p in glob.glob(os.path.join(d, "**", "SKILL.md"), recursive=True):
            rp = os.path.realpath(p)
            if rp in seen or rp.startswith(os.path.realpath(HERE) + os.sep):
                continue
            seen.add(rp)
            m = frontmatter(p)
            if m:
                d = m.get("description", "")
                out.append({"name": m["name"], "description": d, "where": p, "tags": m["tags"],
                            "body": m["body"] if len(d) < SHORT else ""})
    if also:
        with open(also, encoding="utf-8") as f:
            for line in f:
                if ":" in line:
                    n, desc = line.split(": ", 1) if ": " in line else line.split(":", 1)   # names may hold a colon
                    if n.strip():
                        out.append({"name": n.strip(), "description": desc.strip(), "where": "agent's skill list",
                                    "tags": [], "body": ""})
    return out

def norm(s):
    return " " + re.sub(r"[^a-z0-9]+", " ", s.lower()) + " "

def matches(ours, theirs):
    text = norm(theirs["name"] + " " + theirs["description"])
    tname = norm(theirs["name"]).strip()
    hits = []
    if tname.replace(" ", "") in (ours["name"].replace("-", ""), ours["title"].lower()):
        hits.append("same name")
    elif (tname and f" {tname} " in norm(ours["name"])) or norm(ours["name"]) in text or norm(ours["title"]) in text:
        hits.append("name")
    body = norm(theirs.get("body", ""))
    for fn in ours["functions"]:
        w = [x for x in fn["words"] if norm(x) in text]
        wb = [x for x in fn["words"] if x not in w and norm(x) in body]
        if w or wb:
            hits.append(f"{fn['id']} ({', '.join(w + [x + ' [in SKILL.md]' for x in wb])})")
    return hits

def tag_hints(ours, theirs):
    """Tags that share a word with one of our functions. A hint only: never a reason to list a candidate."""
    words = {y for fn in ours["functions"] for x in fn["words"] + [fn["id"]] for y in norm(x).split()}
    return [t for t in theirs.get("tags", []) if set(norm(t).split()) & words]

def scan(extra_dirs, also):
    found = 0
    cands = others(extra_dirs, also)     # this bundle's own SKILL.md files are never candidates
    for ours in manifest()["skills"]:
        for t in cands:
            h = matches(ours, t)
            ws = [w.strip().replace(" [in SKILL.md]", "") for x in h if "(" in x for w in x[x.index("(") + 1:-1].split(",")]
            if "same name" in h or "name" in h or len(ws) >= 2 or any(" " in w for w in ws):   # one phrase is enough
                found += 1
                print(f"OVERLAP? {ours['name']} ~ {t['name']} [{t['where']}]: {'; '.join(h)}")
                desc = t["description"] or "(no description)"
                if t.get("body"):
                    desc += " | SKILL.md: " + " ".join(t["body"].split())[:300]
                print("  theirs: " + desc[:500])
                th = tag_hints(ours, t)
                if th:
                    print("  tags (hint only): " + ", ".join(th))
    return 10 if found else 0

def load_choices():
    try:
        with open(CHOICES, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}

def record(a):
    ours, what = a[0], a[1]
    names = [s["name"] for s in manifest()["skills"]]
    if ours not in names or what not in ("skip", "install"):
        print(__doc__); return 2
    def opt(k):
        return a[a.index(k) + 1] if k in a and a.index(k) + 1 < len(a) else None
    ov = []
    if "--overlaps" in a:
        for x in a[a.index("--overlaps") + 1:]:
            if x.startswith("--"):
                break
            ov.append(x)
    c = load_choices()
    c[ours] = {"install": what == "install", "default": opt("--default") or (ours if what == "install" else None),
               "fallback": opt("--fallback"), "when": opt("--when") or "", "overlaps": ov,
               "decided": datetime.date.today().isoformat()}
    os.makedirs(SETTINGS, exist_ok=True)
    tmp = CHOICES + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(c, f, indent=1)
    os.replace(tmp, CHOICES)
    print(f"saved in {CHOICES}")
    return 0

def main():
    a = sys.argv[1:]
    if a[:1] == ["scan"]:
        dirs = [a[i + 1] for i, x in enumerate(a) if x == "--dir" and i + 1 < len(a)]
        also = a[a.index("--also") + 1] if "--also" in a else None
        return scan(dirs, also)
    if a[:1] == ["record"] and len(a) >= 3:
        return record(a[1:])
    if a[:1] == ["show"]:
        print(json.dumps(load_choices(), indent=1)); return 0
    if a[:1] == ["pending"]:
        c = load_choices()
        p = [s["name"] for s in manifest()["skills"] if s["name"] not in c]
        print("\n".join(p)) if p else None
        return 10 if p else 0
    print(__doc__); return 2

if __name__ == "__main__":
    sys.exit(main())
