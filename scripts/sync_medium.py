#!/usr/bin/env python3
"""Sync latest Medium stories into README.md and regenerate light/dark SVG headers.

Uses only the Python standard library so GitHub Actions stays fast and dependency-free.
"""

from __future__ import annotations

import argparse
import html
import re
import sys
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from pathlib import Path

FEED_URL = "https://medium.com/feed/@wesley-wei"
DEFAULT_MAX_POSTS = 3
TAPE_TEXT = "tfrain"

START_MARKER = "<!-- MEDIUM_ARTICLES:START -->"
END_MARKER = "<!-- MEDIUM_ARTICLES:END -->"

THEMES = {
    "light": {
        "surface": "#f6f8fa",
        "tape_bg": "#ffffff",
        "border": "#d0d7de",
        "divider": "#d8dee4",
        "fg_primary": "#1f2328",
        "fg_muted": "#656d76",
        "fg_subtle": "#8c959f",
        "hole_on": "#1f2328",
        "hole_off": "#d0d7de",
        "sprocket": "#8c959f",
        "status": "#1a7f37",
    },
    "dark": {
        "surface": "#161b22",
        "tape_bg": "#0d1117",
        "border": "#30363d",
        "divider": "#30363d",
        "fg_primary": "#e6edf3",
        "fg_muted": "#8b949e",
        "fg_subtle": "#6e7681",
        "hole_on": "#e6edf3",
        "hole_off": "#30363d",
        "sprocket": "#6e7681",
        "status": "#3fb950",
    },
}


@dataclass(frozen=True)
class Article:
    title: str
    url: str
    date: str
    snippet: str


def fetch_feed(url: str, timeout: int = 20) -> bytes:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": (
                "Mozilla/5.0 (compatible; tfrain-profile-sync/1.0; "
                "+https://github.com/tfrain/tfrain)"
            ),
            "Accept": "application/rss+xml, application/xml, text/xml;q=0.9, */*;q=0.8",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def clean_url(raw_url: str) -> str:
    parts = urllib.parse.urlsplit(raw_url.strip())
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))


def clean_text(raw_text: str) -> str:
    text = html.unescape(raw_text or "").strip()
    text = text.replace("\u200a—\u200a", " — ").replace("\u00a0", " ")
    text = re.sub(r"\s+", " ", text)
    return text


def extract_snippet(description: str) -> str:
    match = re.search(r'<p class="medium-feed-snippet">(.*?)</p>', description or "", re.DOTALL)
    if not match:
        return ""
    raw = re.sub(r"<[^>]+>", "", match.group(1))
    return clean_text(raw)


def parse_articles(xml_bytes: bytes, max_posts: int = DEFAULT_MAX_POSTS) -> list[Article]:
    root = ET.fromstring(xml_bytes)
    channel = root.find("channel")
    if channel is None:
        raise ValueError("Invalid RSS XML: missing <channel> element")

    articles: list[Article] = []
    for item in channel.findall("item"):
        # Formal Medium stories carry at least one <category>; replies/comments carry none.
        categories = [c.text.strip() for c in item.findall("category") if c.text and c.text.strip()]
        if not categories:
            continue

        title_el = item.find("title")
        link_el = item.find("link")
        pub_date_el = item.find("pubDate")
        desc_el = item.find("description")

        if title_el is None or link_el is None or not (title_el.text and link_el.text):
            continue

        url = clean_url(link_el.text)
        title = clean_text(title_el.text)
        description = desc_el.text if desc_el is not None and desc_el.text else ""
        snippet = extract_snippet(description)

        if pub_date_el is not None and pub_date_el.text:
            dt = parsedate_to_datetime(pub_date_el.text.strip())
            date_str = dt.strftime("%Y-%m-%d")
        else:
            date_str = "----/--/--"

        articles.append(Article(title=title, url=url, date=date_str, snippet=snippet))
        if len(articles) >= max_posts:
            break

    return articles


def render_articles_markdown(articles: list[Article]) -> str:
    blocks: list[str] = []
    for a in articles:
        header = f"`{a.date}` &nbsp; **[{a.title}]({a.url})**"
        if a.snippet:
            safe_snippet = html.escape(a.snippet)
            blocks.append(f"{header}<br>\n<sub>{safe_snippet}</sub>")
        else:
            blocks.append(header)
    return "\n\n".join(blocks)


def render_ascii_tape(t: dict[str, str], font: str) -> str:
    """Render an authentic 7-bit ASCII punched paper tape strip encoding TAPE_TEXT."""
    # Tape box: x=612..812 (w=200), y=62..204 (h=142)
    tape_x = 612
    tape_y = 62
    tape_w = 200
    tape_h = 142

    # 6 character columns evenly spaced inside the tape
    col_start_x = tape_x + 30
    col_step_x = 28

    # 7 data tracks (MSB b6 -> LSB b0) with ASR-33 sprocket track between b3 and b2
    row_ys = [
        tape_y + 20,  # b6
        tape_y + 33,  # b5
        tape_y + 46,  # b4
        tape_y + 59,  # b3
        # sprocket at tape_y + 71
        tape_y + 83,  # b2
        tape_y + 96,  # b1
        tape_y + 109,  # b0
    ]
    sprocket_y = tape_y + 71

    elements = [
        f'  <rect x="{tape_x}" y="{tape_y}" width="{tape_w}" height="{tape_h}" rx="4" fill="{t["tape_bg"]}" stroke="{t["border"]}" stroke-width="1"/>',
    ]

    for idx, ch in enumerate(TAPE_TEXT):
        cx = col_start_x + idx * col_step_x
        bits = f"{ord(ch):07b}"
        for bit, cy in zip(bits, row_ys):
            if bit == "1":
                elements.append(f'  <circle cx="{cx}" cy="{cy}" r="3.4" fill="{t["hole_on"]}"/>')
            else:
                elements.append(
                    f'  <circle cx="{cx}" cy="{cy}" r="3.0" fill="none" stroke="{t["hole_off"]}" stroke-width="1"/>'
                )
        # Sprocket feed hole
        elements.append(f'  <circle cx="{cx}" cy="{sprocket_y}" r="1.5" fill="{t["sprocket"]}"/>')
        # Character label at bottom of column
        elements.append(
            f'  <text x="{cx}" y="{tape_y + 130}" text-anchor="middle" font-family="{font}" font-size="10" font-weight="600" font-style="normal" fill="{t["fg_subtle"]}">{html.escape(ch)}</text>'
        )

    return "\n".join(elements)


def render_header_svg(theme_name: str, updated_date: str) -> str:
    t = THEMES[theme_name]
    safe_date = html.escape(updated_date)
    font = "ui-monospace, SFMono-Regular, Menlo, Consolas, monospace"
    tape_svg = render_ascii_tape(t, font)

    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 840 228" width="100%" role="img" aria-labelledby="title desc">
  <title id="title">Wesley Wei (tfrain) — Computing History and Technical Writing</title>
  <desc id="desc">UNIX manual and punched-tape inspired profile header for Wesley Wei.</desc>

  <rect x="0.5" y="0.5" width="839" height="227" rx="6" fill="{t["surface"]}" stroke="{t["border"]}" stroke-width="1"/>

  <!-- Top UNIX man(1) header bar -->
  <text x="28" y="30" font-family="{font}" font-size="11" font-weight="600" font-style="normal" fill="{t["fg_primary"]}">TFRAIN(1)</text>
  <text x="420" y="30" text-anchor="middle" font-family="{font}" font-size="11" font-weight="400" font-style="normal" fill="{t["fg_subtle"]}">COMPUTING HISTORY &amp; TECHNICAL WRITING</text>
  <text x="812" y="30" text-anchor="end" font-family="{font}" font-size="11" font-weight="400" font-style="normal" fill="{t["fg_subtle"]}">UPDATED {safe_date}</text>

  <line x1="28" y1="44" x2="812" y2="44" stroke="{t["divider"]}" stroke-width="1"/>

  <!-- Left editorial title & metadata -->
  <text x="28" y="88" font-family="{font}" font-size="24" font-weight="700" font-style="normal" fill="{t["fg_primary"]}">Wesley Wei</text>
  <text x="28" y="114" font-family="{font}" font-size="13" font-weight="400" font-style="normal" fill="{t["fg_muted"]}">Writing the history of computing — architectures,</text>
  <text x="28" y="133" font-family="{font}" font-size="13" font-weight="400" font-style="normal" fill="{t["fg_muted"]}">engineering bets, and the people behind the machines.</text>

  <text x="28" y="172" font-family="{font}" font-size="11" font-weight="600" font-style="normal" fill="{t["fg_subtle"]}">PUBLICATION</text>
  <text x="128" y="172" font-family="{font}" font-size="12" font-weight="600" font-style="normal" fill="{t["fg_primary"]}">Programmer's Career</text>

  <text x="28" y="194" font-family="{font}" font-size="11" font-weight="600" font-style="normal" fill="{t["fg_subtle"]}">STATUS</text>
  <circle cx="133" cy="190" r="3.5" fill="{t["status"]}"/>
  <text x="144" y="194" font-family="{font}" font-size="12" font-weight="400" font-style="normal" fill="{t["fg_muted"]}">Active · Auto-synced from Medium RSS</text>

  <!-- Right 7-bit ASCII punched paper tape ("tfrain") -->
{tape_svg}
</svg>
"""


def update_readme(readme_path: Path, articles_md: str) -> bool:
    content = readme_path.read_text(encoding="utf-8")
    pattern = re.compile(
        rf"({re.escape(START_MARKER)})(.*?)({re.escape(END_MARKER)})",
        re.DOTALL,
    )
    if not pattern.search(content):
        raise ValueError(f"Could not find {START_MARKER} ... {END_MARKER} markers in {readme_path}")

    replacement = f"{START_MARKER}\n{articles_md}\n{END_MARKER}"
    updated = pattern.sub(lambda _: replacement, content, count=1)
    if updated == content:
        return False

    readme_path.write_text(updated, encoding="utf-8")
    return True


def write_if_changed(path: Path, content: str) -> bool:
    if path.exists() and path.read_text(encoding="utf-8") == content:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description="Sync Medium RSS posts to GitHub profile README.")
    parser.add_argument("--feed-url", default=FEED_URL, help="Medium RSS feed URL")
    parser.add_argument("--feed-file", type=Path, help="Optional local XML file instead of HTTP fetch")
    parser.add_argument("--max-posts", type=int, default=DEFAULT_MAX_POSTS, help="Maximum essays to list")
    parser.add_argument("--repo-root", type=Path, default=Path(__file__).resolve().parent.parent)
    args = parser.parse_args()

    xml_bytes = args.feed_file.read_bytes() if args.feed_file else fetch_feed(args.feed_url)
    articles = parse_articles(xml_bytes, max_posts=args.max_posts)
    if not articles:
        print("Error: no formal articles found in RSS feed; aborting without changes.", file=sys.stderr)
        return 1

    latest_date = articles[0].date
    articles_md = render_articles_markdown(articles)

    readme_changed = update_readme(args.repo_root / "README.md", articles_md)
    light_changed = write_if_changed(
        args.repo_root / "assets" / "header-light.svg",
        render_header_svg("light", latest_date),
    )
    dark_changed = write_if_changed(
        args.repo_root / "assets" / "header-dark.svg",
        render_header_svg("dark", latest_date),
    )

    changed_any = readme_changed or light_changed or dark_changed
    print(f"Synced {len(articles)} essays (latest: {latest_date}). Changed: {changed_any}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
