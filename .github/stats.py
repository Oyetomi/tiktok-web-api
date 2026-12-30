"""Update the visitor and download counters shown on the README.

Visitors come from GitHub and downloads from PyPI. GitHub only keeps 14 days of traffic and PyPI
Stats 180 days, so every run adds the newest days to `traffic.csv` and redraws the badges from the
full history. `workflows/stats.yml` runs this daily and keeps the results on the `stats` branch.

Clones are saved too, but not shown: every CI job takes one, so they mostly count our own work.

    STATS_TOKEN=... python .github/stats.py <folder of the stats branch>
"""
from __future__ import annotations

import csv
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

API = "https://api.github.com/repos/{repo}/traffic/{kind}"
PYPI = "https://pypistats.org/api/packages/tiktokrapi/overall?mirrors=false"
COLUMNS = ("views", "visitors", "clones", "cloners", "pypi")
History = dict[str, dict[str, int]]


def fetch(repo: str, kind: str, token: str) -> list[dict]:
    request = urllib.request.Request(
        API.format(repo=repo, kind=kind),
        headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"},
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.load(response)[kind]


def fetch_pypi(tries: int = 3) -> list[dict]:
    """Downloads per day, without the known mirrors. PyPI Stats is sometimes down for a moment."""
    for left in range(tries - 1, -1, -1):
        try:
            with urllib.request.urlopen(PYPI, timeout=20) as response:
                return [day for day in json.load(response)["data"] if day["category"] == "without_mirrors"]
        except (OSError, ValueError, KeyError) as exc:
            if not left:
                print(f"::warning::PyPI Stats did not answer, so downloads stay as they were: {exc}")
                break
            time.sleep(10)
    return []


def load(path: Path) -> History:
    if not path.exists():
        return {}
    with path.open(newline="") as f:
        return {row["date"]: {c: int(row.get(c) or 0) for c in COLUMNS} for row in csv.DictReader(f)}


def merge(history: History, days: list[dict], total: str, unique: str) -> None:
    """Add GitHub's days. A day can be reported before it is over, so keep the highest count."""
    for day in days:
        row = history.setdefault(day["timestamp"][:10], dict.fromkeys(COLUMNS, 0))
        row[total] = max(row[total], day["count"])
        row[unique] = max(row[unique], day["uniques"])


def merge_pypi(history: History, days: list[dict]) -> None:
    for day in days:
        row = history.setdefault(day["date"], dict.fromkeys(COLUMNS, 0))
        row["pypi"] = max(row["pypi"], day["downloads"])


def save(path: Path, history: History) -> None:
    with path.open("w", newline="") as f:
        out = csv.writer(f, lineterminator="\n")
        out.writerow(("date", *COLUMNS))
        out.writerows((date, *(row[c] for c in COLUMNS)) for date, row in sorted(history.items()))


def short(n: int) -> str:
    """1284 -> 1,284 and 12940 -> 12.9k."""
    for size, unit in ((1_000_000, "M"), (1_000, "k")):
        if n >= size and n >= 10_000:
            return f"{int(n / size * 10) / 10:g}{unit}"
    return f"{n:,}"


def badge(label: str, label_width: int, value: str, color: str) -> str:
    """A badge in the same flat style as the shields.io ones next to it."""
    value_width = sum({",": 4, ".": 4, "M": 9}.get(ch, 7) for ch in value)
    left, right = label_width + 10, value_width + 10
    texts = "".join(
        f'<text x="{x}" y="{y}" textLength="{width}" fill="{fill}"{extra}>{text}</text>'
        for x, width, text in ((5, label_width, label), (left + 5, value_width, value))
        for y, fill, extra in ((15, "#010101", ' fill-opacity=".3"'), (14, "#fff", ""))
    )
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{left + right}" height="20" '
        f'role="img" aria-label="{label}: {value}"><title>{label}: {value}</title>'
        '<linearGradient id="s" x2="0" y2="100%"><stop offset="0" stop-color="#bbb" stop-opacity=".1"/>'
        '<stop offset="1" stop-opacity=".1"/></linearGradient>'
        f'<clipPath id="r"><rect width="{left + right}" height="20" rx="3"/></clipPath>'
        f'<g clip-path="url(#r)"><path fill="#555" d="M0 0h{left}v20H0z"/>'
        f'<path fill="{color}" d="M{left} 0h{right}v20H{left}z"/>'
        f'<path fill="url(#s)" d="M0 0h{left + right}v20H0z"/></g>'
        f'<g font-family="Verdana,Geneva,DejaVu Sans,sans-serif" font-size="11">{texts}</g></svg>\n'
    )


def main() -> int:
    out = Path(sys.argv[1])
    repo = os.environ.get("GITHUB_REPOSITORY", "Oyetomi/tiktok-web-api")
    token = os.environ.get("STATS_TOKEN", "")
    if not token:
        print("::warning::The counters were not updated: the STATS_TOKEN secret is not set.")
        return 0
    try:
        views, clones = fetch(repo, "views", token), fetch(repo, "clones", token)
    except urllib.error.HTTPError as exc:
        print(f"::error::GitHub refused the traffic request ({exc.code}). STATS_TOKEN may have expired.")
        return 1
    history = load(out / "traffic.csv")
    merge(history, views, "views", "visitors")
    merge(history, clones, "clones", "cloners")
    merge_pypi(history, fetch_pypi())
    save(out / "traffic.csv", history)
    visitors, downloads = (short(sum(row[c] for row in history.values())) for c in ("visitors", "pypi"))
    (out / "visitors.svg").write_text(badge("visitors", 43, visitors, "#007ec6"))
    (out / "downloads.svg").write_text(badge("downloads", 59, downloads, "#2f7d32"))
    print(f"{visitors} visitors and {downloads} downloads over {len(history)} days")
    return 0


if __name__ == "__main__":
    sys.exit(main())
