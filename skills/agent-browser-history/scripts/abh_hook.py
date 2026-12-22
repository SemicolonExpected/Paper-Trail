#!/usr/bin/env python3
"""agent-browser-history hook (after each browser tool call). Reads one hook payload on stdin, turns it into a
neutral event (harness.py, using the agent-harness.json the agent wrote at install), finds the page address and
title in the tool's output, and logs the page when the tab is on a new one.
It prints nothing and always exits 0, so it never gets in a tool call's way."""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import abh_common as abh
import harness

def handle(n):
    if n.get("event") != "after_tool" or n.get("kind") != "browser":
        return None
    tool = n.get("tool", "")
    ti = n.get("input") if isinstance(n.get("input"), dict) else {}
    url, title = abh.parse_page(n.get("output", ""))
    via = n.get("via") or abh.via_for(tool, ti)
    requested = (n.get("url") or ti.get("url")) if via == "typed" else None
    if not url:
        if via != "typed" or not requested:
            return None           # no address in the output and none asked for: nothing to log
        url = requested           # the tool said nothing about where it landed: log where it was sent
    if requested and not abh.same_page(requested, url):
        via = "redirect"          # sent to one address, landed on another
    return abh.record(url, title, via, tool=tool, tool_input=ti, session_id=n.get("session", ""), requested=requested)

def main():
    try:
        text = sys.stdin.read()
        if os.environ.get("BROWSERHISTORY_OFF") == "1" or abh.cfg("BROWSERHISTORY_OFF", "0") == "1":
            return 0
        h = harness.load(abh.SETTINGS_DIR)
        raw = harness.read_payload(text, h) if text.strip() else {}
        n = harness.to_neutral(raw, h, abh.SETTINGS_DIR)
        if n:
            handle(n)
        else:
            harness.note_unmapped(abh.STATE, raw, h)
    except Exception as e:  # a broken log must never break the browser
        abh.log_error(f"hook: {type(e).__name__}: {e}")
    return 0

if __name__ == "__main__":
    sys.exit(main())
