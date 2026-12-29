"""Save the demo's examples: `uv run --with pillow --with-editable . python web/scripts/save_examples.py`.

TikTok's picture links expire, so the demo keeps small copies of the covers. Look through them before you
publish, and add posts that show children or passers-by to WITHOUT_COVER.

`preview.jpg` is what people see when the demo's link is shared: "Save picture" in the app, as a JPEG.
"""
from __future__ import annotations

import io
import json
import shutil
import sys
import time
import urllib.request
from collections.abc import Callable
from datetime import timezone
from pathlib import Path

from PIL import Image

from tiktokrapi import Client
from tiktokrapi.app.report import build_report, latest_posts
from tiktokrapi.app.server import POSTS
from tiktokrapi.types import User, Video

ACCOUNTS = ("duolingo", "ryanair", "nasa")
WITHOUT_COVER = {"7705995616794561805", "7695132961343147278"}  # a child, and fans stopped in the street
DEMO = Path(__file__).parents[1] / "demo"


def download(url: str) -> Image.Image:
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=20) as r:
        return Image.open(io.BytesIO(r.read()))


def shrink(picture: Image.Image, target: Path, width: int, height: int) -> None:
    """Cut `picture` to the shape the page shows it in, and save it small."""
    w, h = picture.size
    scale = max(width / w, height / h)
    picture = picture.convert("RGB").resize((max(width, round(w * scale)), max(height, round(h * scale))), Image.Resampling.LANCZOS)
    left, top = (picture.width - width) // 2, (picture.height - height) // 2
    picture.crop((left, top, left + width, top + height)).save(target, "WEBP", quality=72, method=6)


def save(user: User, posts: list[Video], read_at: float, picture: Callable[[str, str], Image.Image] = lambda _, url: download(url)) -> dict[str, object]:
    report = build_report(user, latest_posts(posts)[:POSTS], tz=timezone.utc, now=read_at)
    name = user.unique_id
    shutil.rmtree(DEMO / name, ignore_errors=True)
    (DEMO / name).mkdir(parents=True)
    shrink(picture("avatar", report["creator"]["avatar"]), DEMO / name / "avatar.webp", 192, 192)
    report["creator"]["avatar"] = f"{name}/avatar.webp"
    large = {p["id"] for p in report["posts"] if p["breakout"]} | {p["id"] for p in sorted(report["posts"], key=lambda p: -p["views"])[:6]}
    for post in report["posts"]:
        if post["id"] in WITHOUT_COVER or not post["cover"]:
            post["cover"] = ""
            continue
        size = (330, 440) if post["id"] in large else (120, 160)
        shrink(picture(post["id"], post["cover"]), DEMO / name / f"{post['id']}.webp", *size)
        post["cover"] = f"{name}/{post['id']}.webp"
    (DEMO / f"{name}.json").write_text(json.dumps(report, ensure_ascii=False, separators=(",", ":")) + "\n")
    return {"username": name, "followers": report["creator"]["followers"]}


def main() -> None:
    client = Client()
    index = []
    for name in ACCOUNTS:
        user = client.user_detail(unique_id=name)
        index.append(save(user, list(client.iter_user_posts(user.sec_uid, amount=POSTS + 3)), time.time()))
        print(f"Saved @{name}", file=sys.stderr)
    (DEMO / "index.json").write_text(json.dumps(index) + "\n")


if __name__ == "__main__":
    main()
