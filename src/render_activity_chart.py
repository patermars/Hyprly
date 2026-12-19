#!/usr/bin/env python3
"""Refresh read-only monthly counters and render the README activity chart and badge."""

from datetime import datetime, timezone
from html import escape
from http.client import HTTPException
import json
import math
from pathlib import Path
import sys
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parent.parent
HISTORY = ROOT / ".github/activity/history.json"
OUTPUT = ROOT / "assets/count.svg"
README = ROOT / "README.md"
WORKSPACE = "patermars-hyprly"
COUNTERS = ("monthly-connected-1", "monthly-connected-2", "monthly-connected-3")
BADGE_START = "<!-- activity-badge:start -->"
BADGE_END = "<!-- activity-badge:end -->"


def months_since(start, now):
    first = datetime.strptime(start, "%Y-%m")
    if first.strftime("%Y-%m") != start:
        raise ValueError("Invalid starting month")
    year, month = first.year, first.month
    while (year, month) <= (now.year, now.month):
        yield f"{year:04}-{month:02}"
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)


def updated_date(history):
    stamp = history.get("updatedAt")
    if not stamp:
        return ""
    return datetime.fromisoformat(stamp.replace("Z", "+00:00")).strftime("%b %-d, %Y")


def update_activity_badge(text, history):
    if BADGE_START not in text and BADGE_END not in text:
        return text
    count = history["points"][-1]["reports"] if history["points"] else "unavailable"
    url = f"https://img.shields.io/badge/Active%20Users-{count}-ff686f"
    badge = f"[![Active Users]({url})](#active-users)"
    start = text.index(BADGE_START) + len(BADGE_START)
    end = text.index(BADGE_END, start)
    return text[:start] + "\n" + badge + text[end:]


def fetch_count(slug):
    # Only the desktop reporter may call /up. The base v2 path is read-only.
    if slug not in COUNTERS:
        raise ValueError("Unknown activity counter")
    # The public CDN caches even 404s for four hours. Keep the workflow's
    # cache separate from other visitors, especially around month rollover.
    url = f"https://api.counterapi.dev/v2/{WORKSPACE}/{slug}?source=hyprly"
    request = Request(url, headers={
        "User-Agent": "Hyprly-Stats/2", "Accept": "application/json",
    })
    try:
        with urlopen(request, timeout=8) as response:
            body = response.read(8193)
    except (OSError, HTTPException) as error:
        raise OSError(f"{slug}: {error}") from error
    if len(body) > 8192:
        raise ValueError("Counter response too large")
    result = json.loads(body)
    if not isinstance(result, dict) or result.get("code") != "200":
        raise ValueError(f"Invalid response for {slug}")
    data = result.get("data")
    if (not isinstance(data, dict) or data.get("workspace_slug") != WORKSPACE
            or data.get("slug") != slug):
        raise ValueError(f"Counter identity mismatch for {slug}")
    value = data.get("up_count")
    if type(value) is not int or value < 0:
        raise ValueError(f"Invalid counter value for {slug}")
    return value


def refresh(history, now, fetch=fetch_count):
    # Version 1 contains the old provider's reports. The new counters started
    # at zero. Keep the old counts and add only increments since the last read.
    if history["version"] == 1:
        previous = dict.fromkeys(COUNTERS, 0)
    elif history["version"] == 2:
        previous = history["counterTotals"]
    else:
        raise ValueError("Unknown activity history version")
    totals = {slug: fetch(slug) for slug in COUNTERS}
    for slug, total in totals.items():
        if total < previous[slug]:
            raise ValueError(f"{slug} decreased, check for a reset or stale response")

    # Match src/activity.rs. The previous month accepts delayed reports and
    # the month before it is idle, allowing a final read before reuse.
    reports = {p["month"]: p["reports"] for p in history["points"]}
    months = list(months_since(history["startedMonth"], now))
    if not months or (reports and max(reports) > months[-1]):
        raise ValueError("Activity history extends beyond the current month")
    for month in months[-len(COUNTERS):]:
        slug = COUNTERS[(int(month[5:]) - 1) % len(COUNTERS)]
        reports[month] = reports.get(month, 0) + totals[slug] - previous[slug]
    return {
        "version": 2,
        "startedMonth": history["startedMonth"],
        "updatedAt": now.isoformat().replace("+00:00", "Z"),
        "counterTotals": totals,
        "points": [{"month": m, "reports": reports[m]} for m in sorted(reports)],
    }


def render(history, now):
    points = history["points"]
    left, right, top, bottom = 62, 782, 24, 220
    parts = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="800" height="292" viewBox="0 0 800 292" role="img" aria-labelledby="title desc">',
        '<title id="title">Hyprly activity history</title>',
        '<desc id="desc">Monthly connection reports, not cumulative users or users online now. The current month is incomplete.</desc>',
        '<rect width="800" height="292" fill="#0d1015"/>',
        '<g font-family="sans-serif" fill="#f4f4f5">',
        f'<path d="M{left} {top}V{bottom}H{right}" fill="none" stroke="#f4f4f5" stroke-width="2"/>',
    ]
    if points:
        peak = max(p["reports"] for p in points)
        step = 10 ** max(0, math.floor(math.log10(max(1, peak))))
        upper = max(2, math.ceil(peak * 1.15 / step) * step)

        def x(i):
            return (left + right) / 2 if len(points) == 1 else left + i * (right - left) / (len(points) - 1)

        def y(value):
            return bottom - value * (bottom - top) / upper

        for value in (0, upper // 2, upper):
            yy = y(value)
            parts.append(f'<path d="M{left - 5} {yy:.1f}H{left}" stroke="#f4f4f5" stroke-width="2"/>')
            parts.append(f'<text x="{left - 13}" y="{yy + 5:.1f}" text-anchor="end" font-size="15">{value}</text>')
        path = " ".join(f'{"M" if i == 0 else "L"}{x(i):.1f} {y(p["reports"]):.1f}' for i, p in enumerate(points))
        parts.append(f'<path d="{path}" fill="none" stroke="#ff686f" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/>')
        # A lone point needs a marker; longer histories use only the clean line.
        if len(points) == 1:
            parts.append(f'<circle cx="{x(0):.1f}" cy="{y(points[0]["reports"]):.1f}" r="3" fill="#ff686f"/>')
        for i in sorted({0, (len(points) - 1) // 2, len(points) - 1}):
            point = points[i]
            label = datetime.strptime(point["month"], "%Y-%m").strftime("%b %Y")
            anchor = "middle" if len(points) == 1 else "start" if i == 0 else "end" if i == len(points) - 1 else "middle"
            parts.append(f'<text x="{x(i):.1f}" y="245" text-anchor="{anchor}" font-size="15">{escape(label)}</text>')
    else:
        parts.append('<text x="423" y="125" text-anchor="middle" fill="#a1a1aa" font-size="16">Awaiting the first successful weekly update</text>')
    parts.extend([
        '<text x="422" y="274" text-anchor="middle" font-size="14">Month</text>',
        '<text x="18" y="122" transform="rotate(-90 18 122)" text-anchor="middle" font-size="14">Active User Count</text>',
    ])
    date = updated_date(history)
    updated = "Updated on " + date if date else ""
    parts.append(f'<text x="62" y="289" fill="#a1a1aa" font-size="10">{escape(updated)}</text>')
    parts.append("</g></svg>\n")
    return "\n".join(parts)


def main():
    now = datetime.now(timezone.utc)
    history = json.loads(HISTORY.read_text(encoding="utf-8"))
    try:
        fresh = refresh(history, now)
    except (OSError, HTTPException, ValueError, KeyError, TypeError) as error:
        # An unavailable provider must not erase history or invent zero counts.
        print(f"::warning::CounterAPI refresh deferred, preserving previous data: {error}", file=sys.stderr)
    else:
        HISTORY.write_text(json.dumps(fresh, indent=2) + "\n", encoding="utf-8")
        history = fresh
    OUTPUT.write_text(render(history, now), encoding="utf-8")
    # Both images display the same verified snapshot, including during outages.
    old_readme = README.read_text(encoding="utf-8")
    new_readme = update_activity_badge(old_readme, history)
    if new_readme != old_readme:
        README.write_text(new_readme, encoding="utf-8")


if __name__ == "__main__":
    main()
