#!/usr/bin/env python3
"""Download the Substack RSS feed into _data/substack.json for Jekyll.

On any failure the existing file is left untouched so a Substack outage
never breaks the site build.
"""
import json
import re
import sys
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime
from email.utils import parsedate_to_datetime
from html import unescape

FEED_URL = "https://sushmey.substack.com/feed"
OUT_PATH = "_data/substack.json"
MAX_POSTS = 20


def clean(text):
    return re.sub(r"\s+", " ", unescape(text or "")).strip()


def main():
    req = urllib.request.Request(FEED_URL, headers={"User-Agent": "Mozilla/5.0 (site-build)"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        root = ET.fromstring(resp.read())

    posts = []
    for item in root.iter("item"):
        enclosure = item.find("enclosure")
        pub = item.findtext("pubDate")
        date = parsedate_to_datetime(pub).date().isoformat() if pub else ""
        posts.append({
            "title": clean(item.findtext("title")),
            "description": clean(item.findtext("description")),
            "link": (item.findtext("link") or "").strip(),
            "date": date,
            "image": enclosure.get("url") if enclosure is not None else "",
        })

    if not posts:
        raise RuntimeError("feed contained no posts")

    with open(OUT_PATH, "w", encoding="utf-8") as f:
        json.dump(posts[:MAX_POSTS], f, indent=2, ensure_ascii=False)
        f.write("\n")
    print(f"Wrote {min(len(posts), MAX_POSTS)} posts to {OUT_PATH}")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:  # keep the previous data on failure
        print(f"Substack fetch failed, keeping existing data: {exc}", file=sys.stderr)
        sys.exit(0)
