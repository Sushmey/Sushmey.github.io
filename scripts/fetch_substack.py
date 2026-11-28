#!/usr/bin/env python3
"""Mirror the Substack RSS feed into the Jekyll site.

Writes:
  _data/substack.json    index of posts (used by the /writing/ list)
  _substack/<slug>.html  one page per post (Jekyll collection, full content)

On any failure the existing output is left untouched so a Substack outage
never breaks the site build.
"""
import json
import os
import re
import shutil
import sys
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime
from html import escape, unescape
from html.parser import HTMLParser

FEED_URL = "https://sushmey.substack.com/feed"
DATA_PATH = "_data/substack.json"
POSTS_DIR = "_substack"
MAX_POSTS = 50
NS = {"content": "http://purl.org/rss/1.0/modules/content/"}

VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link",
        "meta", "source", "track", "wbr"}
# Elements dropped entirely (with children).
DROP_TAGS = {"button", "svg", "form", "input", "script", "style"}
# Elements dropped when their class attribute contains one of these.
DROP_CLASSES = ("subscription-widget", "button-wrapper", "image-link-expand",
                "icon-container")


# Browser-like headers: Substack's CDN tends to reject bare script requests.
HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"),
    "Accept": "application/rss+xml, application/xml;q=0.9, text/html;q=0.8, */*;q=0.5",
    "Accept-Language": "en-US,en;q=0.9",
}


def fetch(url, tries=4):
    """GET with retries and backoff on 403/429/5xx. Returns the response body."""
    for attempt in range(tries):
        try:
            req = urllib.request.Request(url, headers=HEADERS)
            with urllib.request.urlopen(req, timeout=30) as resp:
                return resp.read()
        except urllib.error.HTTPError as e:
            if e.code not in (403, 429, 500, 502, 503, 504) or attempt == tries - 1:
                raise
        except urllib.error.URLError:
            if attempt == tries - 1:
                raise
        time.sleep(3 * (attempt + 1))


def clean(text):
    return re.sub(r"\s+", " ", unescape(text or "")).strip()


class Sanitizer(HTMLParser):
    """Strip Substack chrome (subscribe widgets, buttons, icons) from post HTML."""

    def __init__(self):
        super().__init__(convert_charrefs=False)
        self.out = []
        self.skip = 0  # depth inside a dropped element

    def _dropped(self, tag, attrs):
        if tag in DROP_TAGS:
            return True
        cls = dict(attrs).get("class") or ""
        return any(c in cls for c in DROP_CLASSES)

    def _fmt(self, tag, attrs, close=""):
        parts = "".join(
            f' {k}' if v is None else f' {k}="{escape(v, quote=True)}"' for k, v in attrs
        )
        return f"<{tag}{parts}{close}>"

    def handle_starttag(self, tag, attrs):
        if self.skip:
            if tag not in VOID:
                self.skip += 1
            return
        if self._dropped(tag, attrs):
            if tag not in VOID:
                self.skip = 1
            return
        self.out.append(self._fmt(tag, attrs))

    def handle_startendtag(self, tag, attrs):
        if not self.skip and not self._dropped(tag, attrs):
            self.out.append(self._fmt(tag, attrs, " /"))

    def handle_endtag(self, tag):
        if self.skip:
            if tag not in VOID:
                self.skip -= 1
            return
        if tag not in VOID:
            self.out.append(f"</{tag}>")

    def handle_data(self, data):
        if not self.skip:
            self.out.append(data)

    def handle_entityref(self, name):
        if not self.skip:
            self.out.append(f"&{name};")

    def handle_charref(self, name):
        if not self.skip:
            self.out.append(f"&#{name};")


def sanitize(html):
    p = Sanitizer()
    p.feed(html)
    p.close()
    return "".join(p.out).strip()


def is_live(url):
    """False only if Substack says the post is gone (404/410).

    The RSS feed can lag behind unpublishing, so confirm each post still exists.
    Network errors or other statuses are treated as live so a hiccup never hides posts.
    """
    req = urllib.request.Request(url, headers=HEADERS)
    try:
        urllib.request.urlopen(req, timeout=20).close()
    except urllib.error.HTTPError as e:
        return e.code not in (404, 410)
    except Exception:
        return True
    return True


def yaml_str(s):
    return json.dumps(s, ensure_ascii=False)  # JSON strings are valid YAML


def main():
    root = ET.fromstring(fetch(FEED_URL))

    posts = []
    for item in root.iter("item"):
        link = (item.findtext("link") or "").strip()
        slug = link.rstrip("/").rsplit("/", 1)[-1]
        if not slug or not is_live(link):
            continue
        enclosure = item.find("enclosure")
        pub = item.findtext("pubDate")
        dt = parsedate_to_datetime(pub) if pub else None
        posts.append({
            "slug": slug,
            "title": clean(item.findtext("title")),
            "description": clean(item.findtext("description")),
            "link": link,
            "date": dt.date().isoformat() if dt else "",
            "datetime": dt.strftime("%Y-%m-%d %H:%M:%S %z") if dt else "",
            "image": enclosure.get("url") if enclosure is not None else "",
            "html": sanitize(item.findtext("content:encoded", namespaces=NS) or ""),
        })

    if not posts:
        raise RuntimeError("feed contained no posts")
    posts = posts[:MAX_POSTS]

    # Build into a temp dir, then swap, so a mid-run failure keeps old output.
    tmp = POSTS_DIR + ".tmp"
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp)
    for p in posts:
        front = [
            "---",
            "layout: single",
            f"title: {yaml_str(p['title'])}",
            f"date: {p['datetime']}",
            f"excerpt: {yaml_str(p['description'])}",
            f"canonical_url: {yaml_str(p['link'])}",
            f"substack_url: {yaml_str(p['link'])}",
            "author_profile: true",
            "read_time: true",
            "---",
        ]
        if p["image"]:
            front.insert(-1, f"header:\n  og_image: {yaml_str(p['image'])}")
        body = (
            f'<p class="substack-origin"><em>Originally published on '
            f'<a href="{escape(p["link"])}" target="_blank" rel="noopener">Substack</a>.</em></p>\n'
            "{% raw %}\n" + p["html"].replace("{% endraw %}", "") + "\n{% endraw %}\n"
        )
        with open(os.path.join(tmp, p["slug"] + ".html"), "w", encoding="utf-8") as f:
            f.write("\n".join(front) + "\n" + body)

    index = [{k: p[k] for k in ("slug", "title", "description", "link", "date", "image")}
             for p in posts]
    shutil.rmtree(POSTS_DIR, ignore_errors=True)
    os.rename(tmp, POSTS_DIR)
    with open(DATA_PATH, "w", encoding="utf-8") as f:
        json.dump(index, f, indent=2, ensure_ascii=False)
        f.write("\n")
    print(f"Wrote {len(posts)} posts to {POSTS_DIR}/ and {DATA_PATH}")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:  # keep the previous output on failure
        msg = f"Substack fetch failed, keeping existing data: {exc}"
        print(msg, file=sys.stderr)
        # Shows as a yellow warning on the GitHub Actions run summary.
        print(f"::warning title=Substack fetch failed::{msg}")
        sys.exit(0)
