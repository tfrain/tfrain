#!/usr/bin/env python3
"""Sync GitHub profile telemetry into light/dark UNIX man(1) SVG headers.

Uses only the Python standard library and GitHub's native GraphQL API so
GitHub Actions stays fast, dependency-free, and independent of third-party
stat services.
"""

from __future__ import annotations

import argparse
import html
import json
import math
import os
import subprocess
import sys
import urllib.request
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path

DEFAULT_LOGIN = "tfrain"
DISPLAY_NAME = "Wesley Wei"
ROLE_HEADER = "BACKEND &amp; SYSTEMS ENGINEER"
TAGLINE_LINE_1 = "Backend &amp; systems engineer — Go, Java, Linux internals,"
TAGLINE_LINE_2 = "network I/O, performance, and distributed systems."
STACK_LINE = "Go · Java · Linux · Python · Shell"
TAPE_TEXT = "tfrain"

GRAPHQL_ENDPOINT = "https://api.github.com/graphql"
GRAPHQL_QUERY = """
query($login: String!) {
  user(login: $login) {
    createdAt
    repositories(first: 100, ownerAffiliations: OWNER, isFork: false, privacy: PUBLIC) {
      totalCount
      nodes {
        name
        isArchived
        languages(first: 10, orderBy: {field: SIZE, direction: DESC}) {
          edges {
            size
            node {
              name
              color
            }
          }
        }
      }
    }
    contributionsCollection {
      contributionCalendar {
        totalContributions
        weeks {
          contributionDays {
            contributionCount
            date
          }
        }
      }
    }
  }
}
"""

# Exclude markup and build/config files so the codebase bar reflects programming languages.
EXCLUDED_LANGUAGES = {
    "HTML",
    "CSS",
    "SCSS",
    "Less",
    "Roff",
    "Makefile",
    "Dockerfile",
    "Jupyter Notebook",
}

LANGUAGE_SHORT_NAMES = {
    "JavaScript": "JS",
    "TypeScript": "TS",
}

THEMES = {
    "light": {
        "surface": "#f6f8fa",
        "tape_bg": "#ffffff",
        "border": "#d0d7de",
        "divider": "#d8dee4",
        "fg_primary": "#1f2328",
        "fg_muted": "#59636e",
        "fg_subtle": "#818b98",
        "hole_on": "#1f2328",
        "hole_off": "#d0d7de",
        "sprocket": "#8c959f",
        "status": "#1a7f37",
        "other_lang": "#8c959f",
        "pulse": ["#dfe4ea", "#9be9a8", "#40c463", "#30a14e", "#216e39"],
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
        "other_lang": "#6e7681",
        "pulse": ["#21262d", "#0e4429", "#006d32", "#26a641", "#39d353"],
    },
}

FONT_STACK = "ui-monospace, SFMono-Regular, Menlo, Consolas, monospace"


@dataclass(frozen=True)
class LanguageStat:
    name: str
    short_name: str
    pct: float
    color: str


@dataclass(frozen=True)
class ProfileTelemetry:
    login: str
    created_date: date
    latest_date: date
    public_repos: int
    total_contributions_12m: int
    weekly_counts_26w: list[int]
    top_languages: list[LanguageStat]
    other_language_pct: float


def resolve_token() -> str:
    for env_key in ("GITHUB_TOKEN", "GH_TOKEN"):
        token = os.environ.get(env_key, "").strip()
        if token:
            return token
    try:
        res = subprocess.run(
            ["gh", "auth", "token"],
            capture_output=True,
            text=True,
            check=True,
            timeout=10,
        )
        token = res.stdout.strip()
        if token:
            return token
    except (OSError, subprocess.SubprocessError):
        pass
    raise RuntimeError(
        "Missing GitHub token. Set GITHUB_TOKEN / GH_TOKEN or sign in with `gh auth login`."
    )


def fetch_graphql(login: str, token: str, timeout: int = 20) -> dict:
    payload = json.dumps({"query": GRAPHQL_QUERY, "variables": {"login": login}}).encode("utf-8")
    req = urllib.request.Request(
        GRAPHQL_ENDPOINT,
        data=payload,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept": "application/vnd.github+json",
            "User-Agent": f"{login}-profile-sync/2.0",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    if data.get("errors"):
        raise RuntimeError(f"GitHub GraphQL error: {data['errors']}")
    return data


def compute_uptime(created: date, ref: date) -> str:
    years = ref.year - created.year
    months = ref.month - created.month
    if ref.day < created.day:
        months -= 1
    if months < 0:
        years -= 1
        months += 12
    years = max(years, 0)
    months = max(months, 0)
    return f"{years}y {months}m on GitHub (since {created.strftime('%Y-%m')})"


def parse_telemetry(payload: dict, login: str, max_langs: int = 5) -> ProfileTelemetry:
    user = payload.get("data", {}).get("user")
    if not user:
        raise ValueError(f"GitHub user '{login}' not found in GraphQL response")

    created_dt = datetime.fromisoformat(user["createdAt"].replace("Z", "+00:00"))
    created_date = created_dt.date()

    repos_conn = user["repositories"]
    public_repos = int(repos_conn["totalCount"])

    # Normalize each repository to weight 1.0 so vendored assets in one repo do not skew totals.
    weights: dict[str, float] = defaultdict(float)
    colors: dict[str, str] = {}
    for repo in repos_conn.get("nodes") or []:
        if repo.get("isArchived"):
            continue
        edges = [
            e
            for e in (repo.get("languages", {}).get("edges") or [])
            if e.get("size", 0) > 0 and e["node"]["name"] not in EXCLUDED_LANGUAGES
        ]
        repo_total = sum(e["size"] for e in edges)
        if repo_total <= 0:
            continue
        for edge in edges:
            lang_name = edge["node"]["name"]
            weights[lang_name] += edge["size"] / repo_total
            colors[lang_name] = edge["node"].get("color") or "#8b949e"

    total_weight = sum(weights.values())
    ranked = sorted(weights.items(), key=lambda kv: kv[1], reverse=True)
    top_languages: list[LanguageStat] = []
    shown_pct = 0.0
    if total_weight > 0:
        for name, weight in ranked[:max_langs]:
            pct = (weight / total_weight) * 100.0
            shown_pct += pct
            top_languages.append(
                LanguageStat(
                    name=name,
                    short_name=LANGUAGE_SHORT_NAMES.get(name, name),
                    pct=pct,
                    color=colors[name],
                )
            )
    other_pct = max(0.0, 100.0 - shown_pct)

    calendar = user["contributionsCollection"]["contributionCalendar"]
    total_contributions = int(calendar["totalContributions"])
    weeks = calendar.get("weeks") or []

    weekly_counts = [
        sum(int(day["contributionCount"]) for day in (week.get("contributionDays") or []))
        for week in weeks[-26:]
    ]
    if len(weekly_counts) < 26:
        weekly_counts = ([0] * (26 - len(weekly_counts))) + weekly_counts

    latest_date: date | None = None
    for week in reversed(weeks):
        for day in reversed(week.get("contributionDays") or []):
            if int(day["contributionCount"]) > 0:
                latest_date = date.fromisoformat(day["date"])
                break
        if latest_date is not None:
            break
    if latest_date is None:
        latest_date = datetime.now(timezone.utc).date()

    return ProfileTelemetry(
        login=login,
        created_date=created_date,
        latest_date=latest_date,
        public_repos=public_repos,
        total_contributions_12m=total_contributions,
        weekly_counts_26w=weekly_counts,
        top_languages=top_languages,
        other_language_pct=other_pct,
    )


def render_ascii_tape(theme: dict[str, str]) -> str:
    """Render 7-bit ASCII punched paper tape for TAPE_TEXT."""
    lines: list[str] = [
        f'  <rect x="612" y="58" width="200" height="148" rx="4" '
        f'fill="{theme["tape_bg"]}" stroke="{theme["border"]}" stroke-width="1"/>'
    ]

    x_start = 642
    x_step = 28
    # 7 data tracks with sprocket feed hole between bit 3 and bit 4
    bit_ys = [78, 91, 104, 117, 141, 154, 167]
    sprocket_y = 129
    label_y = 191

    for idx, ch in enumerate(TAPE_TEXT):
        cx = x_start + idx * x_step
        bits = f"{ord(ch):07b}"
        for bit, cy in zip(bits, bit_ys):
            if bit == "1":
                lines.append(f'  <circle cx="{cx}" cy="{cy}" r="3.4" fill="{theme["hole_on"]}"/>')
            else:
                lines.append(
                    f'  <circle cx="{cx}" cy="{cy}" r="3.0" fill="none" '
                    f'stroke="{theme["hole_off"]}" stroke-width="1.15"/>'
                )
        lines.append(f'  <circle cx="{cx}" cy="{sprocket_y}" r="1.5" fill="{theme["sprocket"]}"/>')
        lines.append(
            f'  <text x="{cx}" y="{label_y}" text-anchor="middle" font-family="{FONT_STACK}" '
            f'font-size="10" font-weight="600" font-style="normal" fill="{theme["fg_subtle"]}">{html.escape(ch)}</text>'
        )

    return "\n".join(lines)


def render_language_bar(telemetry: ProfileTelemetry, theme: dict[str, str], clip_id: str) -> str:
    bar_x = 28.0
    bar_y = 243.0
    bar_w = 440.0
    bar_h = 6.0

    lines: list[str] = [
        f'  <text x="28" y="236" font-family="{FONT_STACK}" font-size="10" font-weight="600" '
        f'font-style="normal" fill="{theme["fg_subtle"]}">CODEBASE</text>',
        f'  <text x="468" y="236" text-anchor="end" font-family="{FONT_STACK}" font-size="10" '
        f'font-weight="400" font-style="normal" fill="{theme["fg_subtle"]}">PUBLIC NON-FORK REPOS</text>',
        f'  <defs><clipPath id="{clip_id}"><rect x="{bar_x:.0f}" y="{bar_y:.0f}" '
        f'width="{bar_w:.0f}" height="{bar_h:.0f}" rx="3"/></clipPath></defs>',
        f'  <g clip-path="url(#{clip_id})">',
        f'    <rect x="{bar_x:.0f}" y="{bar_y:.0f}" width="{bar_w:.0f}" height="{bar_h:.0f}" '
        f'fill="{theme["divider"]}"/>',
    ]

    segments: list[tuple[float, str]] = [(lang.pct, lang.color) for lang in telemetry.top_languages]
    if telemetry.other_language_pct >= 0.5:
        segments.append((telemetry.other_language_pct, theme["other_lang"]))

    cursor = bar_x
    gap = 1.5
    total_gap = gap * max(len(segments) - 1, 0)
    usable_w = max(bar_w - total_gap, 1.0)
    for idx, (pct, color) in enumerate(segments):
        seg_w = (pct / 100.0) * usable_w
        if idx == len(segments) - 1:
            seg_w = max(bar_x + bar_w - cursor, 0.0)
        if seg_w > 0.2:
            lines.append(
                f'    <rect x="{cursor:.2f}" y="{bar_y:.0f}" width="{seg_w:.2f}" '
                f'height="{bar_h:.0f}" fill="{color}"/>'
            )
        cursor += seg_w + gap
    lines.append("  </g>")

    # Render evenly spaced legends beneath the bar (no <tspan> for cross-renderer fidelity)
    legend_x = 28.0
    legend_y = 266.0
    for lang in telemetry.top_languages:
        pct_str = f"{round(lang.pct)}%"
        label = f"{lang.short_name} {pct_str}"
        lines.append(
            f'  <circle cx="{legend_x + 3.5:.1f}" cy="{legend_y - 3.5:.1f}" r="3.2" fill="{lang.color}"/>'
        )
        lines.append(
            f'  <text x="{legend_x + 11.0:.1f}" y="{legend_y:.0f}" font-family="{FONT_STACK}" '
            f'font-size="10.5" font-weight="400" font-style="normal" fill="{theme["fg_muted"]}">'
            f'{html.escape(label)}</text>'
        )
        # Monospace advance at 10.5px (~6.4px/char) + dot + comfortable gap
        legend_x += 11.0 + len(label) * 6.4 + 20.0

    return "\n".join(lines)


def pulse_color(count: int, max_count: int, palette: list[str]) -> str:
    if count <= 0 or max_count <= 0:
        return palette[0]
    ratio = count / max_count
    if ratio < 0.25:
        return palette[1]
    if ratio < 0.50:
        return palette[2]
    if ratio < 0.78:
        return palette[3]
    return palette[4]


def render_activity_pulse(telemetry: ProfileTelemetry, theme: dict[str, str]) -> str:
    x_start = 520.0
    x_end = 812.0
    baseline_y = 267.0
    max_h = 23.0
    counts = telemetry.weekly_counts_26w
    n = len(counts)
    bar_w = 8.0
    gap = (x_end - x_start - n * bar_w) / max(n - 1, 1)
    max_count = max(counts) if counts else 0
    total_26w = sum(counts)

    lines: list[str] = [
        f'  <text x="520" y="236" font-family="{FONT_STACK}" font-size="10" font-weight="600" '
        f'font-style="normal" fill="{theme["fg_subtle"]}">PULSE · 26W</text>',
        f'  <text x="812" y="236" text-anchor="end" font-family="{FONT_STACK}" font-size="10" '
        f'font-weight="400" font-style="normal" fill="{theme["fg_subtle"]}">{total_26w:,} events</text>',
    ]

    for idx, count in enumerate(counts):
        bx = x_start + idx * (bar_w + gap)
        if count <= 0 or max_count <= 0:
            bh = 2.0
        else:
            # Mild power curve keeps median weeks legible even when one week spikes.
            scaled = math.pow(count / max_count, 0.72)
            bh = max(3.5, scaled * max_h)
        by = baseline_y - bh
        fill = pulse_color(count, max_count, theme["pulse"])
        lines.append(
            f'  <rect x="{bx:.2f}" y="{by:.2f}" width="{bar_w:.1f}" height="{bh:.2f}" '
            f'rx="1.5" fill="{fill}"/>'
        )

    return "\n".join(lines)


def render_header_svg(theme_name: str, telemetry: ProfileTelemetry) -> str:
    t = THEMES[theme_name]
    safe_date = html.escape(telemetry.latest_date.isoformat())
    uptime = html.escape(compute_uptime(telemetry.created_date, telemetry.latest_date))
    signal = html.escape(
        f"{telemetry.total_contributions_12m:,} contributions / 12m · {telemetry.public_repos} public repos"
    )

    tape_svg = render_ascii_tape(t)
    lang_svg = render_language_bar(telemetry, t, clip_id=f"lang-bar-{theme_name}")
    pulse_svg = render_activity_pulse(telemetry, t)

    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 840 284" width="100%" role="img" aria-labelledby="title desc">
  <title id="title">{html.escape(DISPLAY_NAME)} ({html.escape(telemetry.login)}) — Backend and Systems Engineer</title>
  <desc id="desc">UNIX man(1) and 7-bit punched-tape profile header with live GitHub telemetry for {html.escape(telemetry.login)}.</desc>

  <rect x="0.5" y="0.5" width="839" height="283" rx="6" fill="{t["surface"]}" stroke="{t["border"]}" stroke-width="1"/>

  <!-- Top UNIX man(1) header bar -->
  <text x="28" y="29" font-family="{FONT_STACK}" font-size="11" font-weight="600" font-style="normal" fill="{t["fg_primary"]}">TFRAIN(1)</text>
  <text x="420" y="29" text-anchor="middle" font-family="{FONT_STACK}" font-size="11" font-weight="400" font-style="normal" fill="{t["fg_subtle"]}">{ROLE_HEADER}</text>
  <text x="812" y="29" text-anchor="end" font-family="{FONT_STACK}" font-size="11" font-weight="400" font-style="normal" fill="{t["fg_subtle"]}">UPDATED {safe_date}</text>

  <line x1="28" y1="43" x2="812" y2="43" stroke="{t["divider"]}" stroke-width="1"/>

  <!-- Left identity & system metadata -->
  <text x="28" y="84" font-family="{FONT_STACK}" font-size="24" font-weight="700" font-style="normal" fill="{t["fg_primary"]}">{html.escape(DISPLAY_NAME)}</text>
  <text x="184" y="84" font-family="{FONT_STACK}" font-size="13" font-weight="400" font-style="normal" fill="{t["fg_subtle"]}">@{html.escape(telemetry.login)}</text>
  <text x="28" y="109" font-family="{FONT_STACK}" font-size="13" font-weight="400" font-style="normal" fill="{t["fg_muted"]}">{TAGLINE_LINE_1}</text>
  <text x="28" y="128" font-family="{FONT_STACK}" font-size="13" font-weight="400" font-style="normal" fill="{t["fg_muted"]}">{TAGLINE_LINE_2}</text>

  <text x="28" y="161" font-family="{FONT_STACK}" font-size="11" font-weight="600" font-style="normal" fill="{t["fg_subtle"]}">STACK</text>
  <text x="114" y="161" font-family="{FONT_STACK}" font-size="12" font-weight="600" font-style="normal" fill="{t["fg_primary"]}">{STACK_LINE}</text>

  <text x="28" y="182" font-family="{FONT_STACK}" font-size="11" font-weight="600" font-style="normal" fill="{t["fg_subtle"]}">UPTIME</text>
  <text x="114" y="182" font-family="{FONT_STACK}" font-size="12" font-weight="400" font-style="normal" fill="{t["fg_muted"]}">{uptime}</text>

  <text x="28" y="203" font-family="{FONT_STACK}" font-size="11" font-weight="600" font-style="normal" fill="{t["fg_subtle"]}">SIGNAL</text>
  <circle cx="118.5" cy="199" r="3.5" fill="{t["status"]}"/>
  <text x="129" y="203" font-family="{FONT_STACK}" font-size="12" font-weight="400" font-style="normal" fill="{t["fg_muted"]}">{signal}</text>

  <!-- Right 7-bit ASCII punched paper tape ("tfrain") -->
{tape_svg}

  <!-- Bottom live GitHub telemetry strip -->
  <line x1="28" y1="219" x2="812" y2="219" stroke="{t["divider"]}" stroke-width="1"/>
  <line x1="494" y1="227" x2="494" y2="270" stroke="{t["divider"]}" stroke-width="1"/>

  <!-- Codebase language breakdown -->
{lang_svg}

  <!-- 26-week contribution pulse -->
{pulse_svg}
</svg>
"""


def write_if_changed(path: Path, content: str) -> bool:
    if path.exists() and path.read_text(encoding="utf-8") == content:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description="Sync GitHub telemetry into profile SVG headers.")
    parser.add_argument("--login", default=DEFAULT_LOGIN, help="GitHub username")
    parser.add_argument("--input-json", type=Path, help="Optional GraphQL JSON file instead of HTTP fetch")
    parser.add_argument("--repo-root", type=Path, default=Path(__file__).resolve().parent.parent)
    args = parser.parse_args()

    if args.input_json:
        payload = json.loads(args.input_json.read_text(encoding="utf-8"))
    else:
        token = resolve_token()
        payload = fetch_graphql(args.login, token)

    telemetry = parse_telemetry(payload, login=args.login)
    light_changed = write_if_changed(
        args.repo_root / "assets" / "header-light.svg",
        render_header_svg("light", telemetry),
    )
    dark_changed = write_if_changed(
        args.repo_root / "assets" / "header-dark.svg",
        render_header_svg("dark", telemetry),
    )

    changed_any = light_changed or dark_changed
    langs_summary = ", ".join(f"{l.short_name}:{round(l.pct)}%" for l in telemetry.top_languages)
    print(
        f"Synced @{telemetry.login} (latest: {telemetry.latest_date}, "
        f"12m: {telemetry.total_contributions_12m}, repos: {telemetry.public_repos}, "
        f"langs: {langs_summary}). Changed: {changed_any}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
