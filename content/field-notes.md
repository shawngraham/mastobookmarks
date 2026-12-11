---
title: "Mastodon - to - Garden workflow"
stage: budding
date: 2026-12-11
tags: [how-to, mastodon]
---

# An experiment

I book mark stuff on Mastodon all the time. Sometimes I favourite it; this might mean I really liked it, it might be a way of signalling to the writer that I appreciated the thought, it might only mean 'I acknowledge your response'. It might be that I meant to bookmark it.

This digital garden template I developed for students to use in one of my classes.

_but!_

I thought to myself, mastodon has an API, I don't like searching for things, and I do like trying to see how things interconnect. Thus I set out to wire this repo to my mastodon account such that my computer will ping Mastodon once a week, grab any bookmarks/favourites, make a notecard, and place the notecard in this repo.

I could probably do this all in a single github action, but for now there's a pause where I can look at things on my own computer before trying it out on the interwebs.

## How

Step 1: Create a Mastodon Access Token

    Log into your Mastodon server (e.g., https://scholar.social).

    Go to Preferences → Development → New Application.

    Give it a name (e.g., Markdown Archive Sync).

    Under Scopes, check:

        read:bookmarks[1]

        read:favourites[3]
        (Uncheck everything else if you want minimal permissions.)

    Click Submit, open the app, and copy Your access token.

Step 2: Create the Config File

```
mkdir -p ~/.config/mastodon_sync
cat << 'EOF' > ~/.config/mastodon_sync/config.json
{
  "instance": "https://YOUR_MASTODON_SERVER",
  "access_token": "PASTE_YOUR_ACCESS_TOKEN_HERE",
  "output_dir": "~/MastodonNotes"
}
EOF
chmod 600 ~/.config/mastodon_sync/config.json
```
Step 3: Create the Sync Script

```
mkdir -p ~/bin
```

Make this:

```
#!/usr/bin/env python3
"""
Poll Mastodon bookmarks and favourites and write them as Markdown files
with YAML frontmatter. Uses only Python 3 standard library.
"""

import argparse
from datetime import datetime
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import re
import sys
import urllib.error
import urllib.parse
import urllib.request


CONFIG_PATH = Path.home() / ".config" / "mastodon_sync" / "config.json"
STATE_PATH = Path.home() / ".config" / "mastodon_sync" / "state.json"
USER_AGENT = "MastodonMarkdownSync/1.0"


class MastodonHTMLConverter(HTMLParser):
    """Convert Mastodon status HTML into clean Markdown and plain text."""

    def __init__(self, as_markdown=True):
        super().__init__(convert_charrefs=True)
        self.as_markdown = as_markdown
        self.out = []
        self.in_a = False
        self.a_href = None
        self.a_classes = set()
        self.a_buf = []
        self.in_blockquote = False

    def handle_starttag(self, tag, attrs):
        attr_dict = dict(attrs)
        classes = set(attr_dict.get("class", "").split())

        if tag == "br":
            self.out.append("\n" if self.as_markdown else " ")
        elif tag == "p":
            if self.out and not "".join(self.out).endswith("\n\n"):
                self.out.append("\n\n" if self.as_markdown else " ")
        elif tag == "li":
            self.out.append("\n- " if self.as_markdown else " ")
        elif tag == "blockquote":
            self.in_blockquote = True
            if self.as_markdown:
                self.out.append("\n> ")
        elif tag == "a":
            self.in_a = True
            self.a_href = attr_dict.get("href", "")
            self.a_classes = classes
            self.a_buf = []

    def handle_endtag(self, tag):
        if tag == "p":
            if self.as_markdown:
                self.out.append("\n\n")
            else:
                self.out.append(" ")
        elif tag == "blockquote":
            self.in_blockquote = False
            if self.as_markdown:
                self.out.append("\n\n")
        elif tag == "a" and self.in_a:
            text = "".join(self.a_buf).strip()
            href = self.a_href or ""
            if not self.as_markdown:
                self.out.append(text)
            elif "hashtag" in self.a_classes or text.startswith("#"):
                self.out.append(text)
            elif "mention" in self.a_classes or text.startswith("@"):
                self.out.append(f"[{text}]({href})" if href else text)
            elif href and (text == href or text.rstrip("/") == href.rstrip("/")):
                self.out.append(href)
            elif href:
                self.out.append(f"[{text}]({href})")
            else:
                self.out.append(text)

            self.in_a = False
            self.a_href = None
            self.a_classes = set()
            self.a_buf = []

    def handle_data(self, data):
        if self.in_a:
            self.a_buf.append(data)
        else:
            if self.in_blockquote and self.as_markdown:
                data = data.replace("\n", "\n> ")
            self.out.append(data)

    def get_text(self):
        result = "".join(self.out).strip()
        if self.as_markdown:
            result = re.sub(r"\n{3,}", "\n\n", result)
        else:
            result = re.sub(r"\s+", " ", result)
        return result


def html_to_markdown(html_str):
    parser = MastodonHTMLConverter(as_markdown=True)
    parser.feed(html_str or "")
    parser.close()
    return parser.get_text()


def html_to_plain(html_str):
    parser = MastodonHTMLConverter(as_markdown=False)
    parser.feed(html_str or "")
    parser.close()
    return parser.get_text()


def parse_link_header(link_header):
    """Extract rel -> {url, min_id, max_id} from HTTP Link header."""
    links = {}
    if not link_header:
        return links
    for part in link_header.split(","):
        match = re.match(r'\s*<([^>]+)>\s*;\s*rel="([^"]+)"', part)
        if match:
            url, rel = match.groups()
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
            links[rel] = {
                "url": url,
                "min_id": qs.get("min_id", [None])[0],
                "max_id": qs.get("max_id", [None])[0],
            }
    return links


def api_get(url, token):
    req = urllib.request.Request(
        url,
        headers={
            "Authorization": f"Bearer {token}",
            "User-Agent": USER_AGENT,
            "Accept": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            links = parse_link_header(resp.headers.get("Link", ""))
            return data, links
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {e.code} for {url}: {body}") from e


def fetch_new_items(instance, token, endpoint, state, backfill=False):
    """
    Fetch new bookmarks or favourites using Link-header min_id cursor.
    Mastodon bookmarks/favourites use internal IDs in Link headers rather than
    status IDs, so we persist the latest `prev` min_id between weekly polls.
    """
    base_url = f"{instance.rstrip('/')}/api/v1/{endpoint}"
    cursor_key = f"{endpoint}_min_id"
    seen_key = f"{endpoint}_seen_ids"

    saved_min_id = state.get(cursor_key)
    seen_ids = set(state.get(seen_key, []))
    collected = []
    newest_min_id = saved_min_id

    if saved_min_id and not backfill:
        # Poll forward from last saved min_id
        next_url = f"{base_url}?min_id={urllib.parse.quote(saved_min_id)}&limit=40"
        while next_url:
            items, links = api_get(next_url, token)
            if not items:
                break
            collected.extend(items)
            prev_info = links.get("prev")
            if prev_info and prev_info.get("min_id"):
                newest_min_id = prev_info["min_id"]
                next_url = prev_info["url"]
            else:
                next_url = None
    else:
        # Initial run (latest 40) or full backfill
        next_url = f"{base_url}?limit=40"
        first_page = True
        while next_url:
            items, links = api_get(next_url, token)
            if not items:
                break
            if first_page:
                prev_info = links.get("prev")
                if prev_info and prev_info.get("min_id"):
                    newest_min_id = prev_info["min_id"]
                first_page = False
            collected.extend(items)
            if backfill and links.get("next"):
                next_url = links["next"]["url"]
            else:
                next_url = None

    new_items = []
    for item in collected:
        sid = str(item["id"])
        if sid not in seen_ids:
            new_items.append(item)
            seen_ids.add(sid)

    if newest_min_id:
        state[cursor_key] = newest_min_id
    # Keep recent seen IDs bounded to avoid unbounded state growth
    state[seen_key] = list(seen_ids)[-5000:]
    return new_items


def to_local_date(iso_str):
    # Replace trailing 'Z' for compatibility with Python < 3.11
    dt = datetime.fromisoformat(iso_str.replace("Z", "+00:00"))
    return dt.astimezone().strftime("%Y-%m-%d")


def yaml_quote(value):
    # json.dumps produces valid YAML double-quoted strings with proper escaping
    return json.dumps(value, ensure_ascii=False)


def build_markdown(status, kind, poll_date):
    target = status.get("reblog") or status
    spoiler = (target.get("spoiler_text") or "").strip()
    plain_body = html_to_plain(target.get("content") or "")
    md_body = html_to_markdown(target.get("content") or "")

    if spoiler:
        title = spoiler
    elif plain_body:
        title = plain_body[:30].strip()
    else:
        title = f"Post {target['id']}"

    posted_date = to_local_date(target["created_at"])
    tags = [t["name"] for t in target.get("tags", []) if t.get("name")]
    tags_yaml = "[" + ", ".join(tags) + "]"

    account = target.get("account") or {}
    acct = account.get("acct", "")
    author_name = account.get("display_name") or account.get("username") or acct
    post_url = target.get("url") or target.get("uri") or ""

    # Use bookmarked_date per your schema (for favourites, also record favourited_date)
    date_field_lines = []
    if kind == "bookmarks":
        date_field_lines.append(f"bookmarked_date: {poll_date}")
    else:
        date_field_lines.append(f"favourited_date: {poll_date}")

    lines = [
        "---",
        f"title: {yaml_quote(title)}",
        f"posted_date: {posted_date}",
        *date_field_lines,
        f"date: {poll_date}",
        f"tags: {tags_yaml}",
        f"type: {kind[:-1]}",  # "bookmark" or "favourite"
        f"author: {yaml_quote(f'{author_name} (@{acct})')}",
        f"url: {post_url}",
        "---",
        "",
    ]

    if spoiler:
        lines.append(f"**CW:** {spoiler}\n")

    if md_body:
        lines.append(md_body)

    media = target.get("media_attachments") or []
    if media:
        lines.append("")
        for m in media:
            m_url = m.get("url") or m.get("remote_url") or ""
            alt = (m.get("description") or m.get("type") or "attachment").replace("\n", " ")
            if m.get("type") == "image":
                lines.append(f"![{alt}]({m_url})")
            else:
                lines.append(f"- [{alt}]({m_url})")

    card = target.get("card")
    if card and card.get("url"):
        card_title = card.get("title") or card["url"]
        lines.append(f"\n> Link: [{card_title}]({card['url']})")

    lines.append("")
    return "\n".join(lines), posted_date, target["id"]


def load_json(path, default):
    if path.exists():
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    return default


def save_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)


def main():
    parser = argparse.ArgumentParser(description="Sync Mastodon bookmarks & favourites to Markdown.")
    parser.add_argument("--backfill", action="store_true", help="Fetch full history on initial run.")
    args = parser.parse_args()

    if not CONFIG_PATH.exists():
        print(f"Missing config file: {CONFIG_PATH}", file=sys.stderr)
        sys.exit(1)

    config = load_json(CONFIG_PATH, {})
    instance = config["instance"]
    token = config["access_token"]
    output_dir = Path(os.path.expanduser(config["output_dir"]))
    output_dir.mkdir(parents=True, exist_ok=True)

    state = load_json(STATE_PATH, {})
    poll_date = datetime.now().astimezone().strftime("%Y-%m-%d")

    written = 0
    for endpoint in ("bookmarks", "favourites"):
        items = fetch_new_items(instance, token, endpoint, state, backfill=args.backfill)
        for status in items:
            md_content, posted_date, status_id = build_markdown(status, endpoint, poll_date)
            kind_singular = endpoint[:-1]
            filename = f"{posted_date}-{kind_singular}-{status_id}.md"
            filepath = output_dir / filename
            if not filepath.exists():
                filepath.write_text(md_content, encoding="utf-8")
                written += 1

    save_json(STATE_PATH, state)
    print(f"[{datetime.now().isoformat(timespec='seconds')}] Sync complete. Wrote {written} new files.")


if __name__ == "__main__":
    main()
```

Make it executable and test:

```
chmod +x ~/bin/mastodon_sync.py
/usr/bin/python3 ~/bin/mastodon_sync.py
```

Step 4 Crontab

Open crontab (and make sure you know where your python is located using `which python`):

```
crontab -e
```

Add this:
```
0 9 * * 0 /usr/bin/python3 /Users/YOUR_USERNAME/bin/mastodon_sync.py >> /Users/YOUR_USERNAME/Library/Logs/mastodon_sync.log 2>&1
```
and that'll be Sunday mornings sorted out.

<!-- AUTO-SERENDIPITY:START -->
## Auto-Serendipity

### Most Similar
- [[Mastodon tip that I saw someon]] *(similarity: 0.52)* <!-- serendipity:similar -->
- [[An excellent new tool for the]] *(similarity: 0.44)* <!-- serendipity:similar -->
- [[I reached out to the Humanitie]] *(similarity: 0.42)* <!-- serendipity:similar -->

### Most Dissimilar
- [[Any car can be a flying car if]] *(similarity: -0.19)* <!-- serendipity:dissimilar -->
- [[Line one of this Kirschenbaum-]] *(similarity: -0.11)* <!-- serendipity:dissimilar -->

<!-- AUTO-SERENDIPITY:END -->
