#!/usr/bin/env python3
"""agent-browser-history by hand, for agents without hooks (or to log a page the hook missed).
  abh_log.py --url URL [--title T] [--via typed|click|form|key|back|forward|new tab|redirect|page|other]
             [--tab ID] [--requested URL]
  abh_log.py --tool TOOL_NAME [--tab ID] < tool_output.txt    finds the address and title in a browser tool's output
Prints the logged line, or "unchanged" when the tab was already on that page."""
import argparse, json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import abh_common as abh

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url"); ap.add_argument("--title"); ap.add_argument("--via")
    ap.add_argument("--tab"); ap.add_argument("--tool", default=""); ap.add_argument("--requested")
    ap.add_argument("--session-id", default=os.environ.get("BROWSERHISTORY_SESSION_ID", ""))
    a = ap.parse_args()
    url, title = a.url, a.title
    if not url and not sys.stdin.isatty():
        u, t = abh.parse_page(sys.stdin.read())
        url, title = u, title or t
    url = url or a.requested
    if not url:
        print("no address given or found", file=sys.stderr); return 2
    ti = {"window": a.tab} if a.tab else {}
    via = a.via or (abh.via_for(a.tool, ti) if a.tool else "typed")
    if a.requested and not abh.same_page(a.requested, url):
        via = "redirect"
    e = abh.record(url, title, via, tool=a.tool or "manual", tool_input=ti, session_id=a.session_id,
                   requested=a.requested)
    print(json.dumps(e, ensure_ascii=False) if e else "unchanged")
    return 0

if __name__ == "__main__":
    sys.exit(main())
