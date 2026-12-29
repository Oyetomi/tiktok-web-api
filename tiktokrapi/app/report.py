"""Turns a profile and its latest posts into the numbers the creator screen shows. No network."""
from __future__ import annotations

import time
from collections import defaultdict
from collections.abc import Callable, Hashable, Iterable, Sequence
from datetime import datetime, timedelta, timezone, tzinfo
from statistics import NormalDist, median
from typing import Any
from zoneinfo import ZoneInfo

from ..types import User, Video

BREAKOUT = 3.0  # a post with this many times the typical views
SETTLED_AFTER = 48 * 3600  # newer posts are still collecting views
MIN_GROUP = 4  # fewer posts than this say nothing about what works
COMPARISONS = 5  # time, weekday, length, sound and hashtag
WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
LENGTHS = ((15, "Under 15 s"), (30, "15 to 30 s"), (60, "30 to 60 s"), (180, "1 to 3 min"))


def zone(name: str, offset_minutes: int = 0) -> tzinfo:
    """The time zone called `name`, or a fixed offset where that name is unknown."""
    try:
        return ZoneInfo(name)
    except (ValueError, OSError, KeyError):  # ZoneInfoNotFoundError is a KeyError
        limit = 14 * 60
        return timezone(timedelta(minutes=max(-limit, min(limit, offset_minutes))))


def latest_posts(posts: Iterable[Video]) -> list[Video]:
    """`posts` newest first, without old ones that only show up because they are pinned."""
    items = [p for p in posts if p.create_time]
    regular = [p.create_time for p in items if not p.is_pinned]
    oldest = min(regular, default=0)
    return sorted((p for p in items if p.create_time >= oldest), key=lambda p: -p.create_time)


def build_report(
    user: User, posts: Iterable[Video], *, tz: tzinfo = timezone.utc, now: float | None = None
) -> dict[str, Any]:
    """Everything the creator screen shows, ready for JSON.

    A typical post is the median of the posts that are at least two days old. Each post is
    compared with it, and a post with three times the typical views is a breakout.
    """
    now = time.time() if now is None else now
    recent = latest_posts(posts)
    settled = [p for p in recent if now - p.create_time >= SETTLED_AFTER]
    base = settled if len(settled) >= MIN_GROUP else recent
    typical = median([_views(p) for p in base]) if base else 0
    rows = [_row(p, typical, now) for p in recent]
    rates = [r["engagement"] for r in rows if r["engagement"] is not None]
    when = {p.id: datetime.fromtimestamp(p.create_time, tz) for p in recent}
    for row in rows:
        row["weekday"], row["hour"] = when[row["id"]].weekday(), when[row["id"]].hour
    return {
        "creator": _creator(user),
        "summary": {
            "posts": len(rows),
            "typical_views": round(typical),
            "breakouts": sum(r["breakout"] for r in rows),
            "engagement": round(median(rates), 4) if rates else None,
            "per_week": _per_week(recent),
            "since": recent[-1].create_time if recent else 0,
        },
        "posts": rows,
        "reactions": _reactions(rows),
        "patterns": {
            "time": _compare(base, lambda p: [_time_block(when[p.id])], by_name=True),
            "weekday": _compare(base, lambda p: [WEEKDAYS[when[p.id].weekday()]], order=WEEKDAYS),
            "length": _compare(base, lambda p: [_length_name(p)], order=[*(n for _, n in LENGTHS), "Over 3 min", "Photos"]),
            "sound": _compare(base, _sound_names),
            "hashtag": _compare(base, lambda p: sorted({f"#{h.name.lower()}" for h in p.hashtags if h.name})),
        },
        "read_at": round(now),
    }


def _views(p: Video) -> int:
    return p.stats.play_count if p.stats else 0


def _https(url: str | None) -> str:
    return url if url and url.startswith("https://") else ""


def _creator(u: User) -> dict[str, Any]:
    stats = u.stats
    return {
        "username": u.unique_id,
        "name": u.nickname or u.unique_id,
        "bio": u.signature,
        "verified": u.verified,
        "avatar": _https(u.avatar_medium or u.avatar_larger or u.avatar_thumb),
        "url": u.url,
        "followers": stats.follower_count if stats else 0,
        "likes": stats.heart_count if stats else 0,
        "videos": stats.video_count if stats else 0,
    }


def _row(p: Video, typical: float, now: float) -> dict[str, Any]:
    s = p.stats
    views = _views(p)
    reactions = s.digg_count + s.comment_count + s.share_count + s.collect_count if s else 0
    ratio = views / typical if typical else 0.0
    cover = p.images[0] if p.images else (p.video.cover or p.video.origin_cover if p.video else "")
    return {
        "id": p.id,
        "url": p.url,
        "caption": p.desc or p.image_title,
        "cover": _https(cover),
        "created": p.create_time,
        "seconds": p.video.duration if p.video and not p.is_photo else 0,
        "photos": len(p.images),
        "sound": p.music.title if p.music else "",
        "views": views,
        "likes": s.digg_count if s else 0,
        "comments": s.comment_count if s else 0,
        "shares": s.share_count if s else 0,
        "saves": s.collect_count if s else 0,
        "engagement": round(reactions / views, 4) if views else None,
        "ratio": round(ratio, 2),
        "breakout": ratio >= BREAKOUT,
        "fresh": now - p.create_time < SETTLED_AFTER,
        "pinned": p.is_pinned,
    }


def _per_week(recent: Sequence[Video]) -> float | None:
    if len(recent) < 2:
        return None
    days = (recent[0].create_time - recent[-1].create_time) / 86400
    return round((len(recent) - 1) / days * 7, 1) if days >= 1 else None


def _reactions(rows: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """Likes, comments, shares and saves per 1,000 views, for breakouts and for the other posts."""
    kinds = ("likes", "comments", "shares", "saves")
    seen = [r for r in rows if r["views"]]

    def middle(rates: Sequence[float]) -> float | None:
        return round(median(rates), 2) if rates else None

    out = []
    for kind in kinds:
        big = [1000 * r[kind] / r["views"] for r in seen if r["breakout"]]
        rest = [1000 * r[kind] / r["views"] for r in seen if not r["breakout"]]
        out.append({"kind": kind, "all": middle(big + rest), "breakouts": middle(big), "others": middle(rest),
                    "verdict": _verdict(big, rest, _needed(len(kinds)))})
    return out


def _needed(tests: int) -> float:
    """How far from chance a result must be when this many are looked at together."""
    return NormalDist().inv_cdf(1 - 0.025 / max(tests, 1))


def _time_block(at: datetime) -> str:
    start = at.hour // 3 * 3
    return f"{start:02}:00 to {(start + 3) % 24:02}:00"


def _length_name(p: Video) -> str:
    if p.is_photo:
        return "Photos"
    seconds = p.video.duration if p.video else 0
    return next((name for limit, name in LENGTHS if seconds < limit), "Over 3 min")


def _sound_names(p: Video) -> list[Hashable]:
    if not p.music or not p.music.id:
        return []
    if p.music.original:
        return ["Original sound"]
    by = f" by {p.music.author_name}" if p.music.author_name else ""
    return [f"{p.music.title or 'Untitled sound'}{by}"]


def _compare(
    posts: Sequence[Video],
    names: Callable[[Video], Iterable[Hashable]],
    *,
    order: Sequence[str] = (),
    by_name: bool = False,
) -> list[dict[str, Any]]:
    """Group posts and compare the views of each group with the views of all other posts."""
    groups: dict[Any, list[int]] = defaultdict(list)
    for i, post in enumerate(posts):
        for name in names(post):
            groups[name].append(i)
    views = [_views(p) for p in posts]
    # Testing seven weekdays gives luck seven chances, and so do five tables, so both need stronger evidence.
    tests = sum(len(g) >= MIN_GROUP and len(posts) - len(g) >= MIN_GROUP for g in groups.values())
    needed = _needed(tests * COMPARISONS)
    out = []
    for name, members in groups.items():
        chosen = set(members)
        mine = [views[i] for i in members]
        rest = [v for i, v in enumerate(views) if i not in chosen]
        other = median(rest) if rest else 0
        out.append({
            "name": name,
            "posts": [posts[i].id for i in members],
            "typical_views": round(median(mine)),
            "ratio": round(median(mine) / other, 2) if other else None,
            "verdict": _verdict(mine, rest, needed),
        })
    if by_name:
        return sorted(out, key=lambda g: g["name"])
    if order:
        return sorted(out, key=lambda g: order.index(g["name"]))
    return sorted(out, key=lambda g: (-len(g["posts"]), -g["typical_views"], g["name"]))


def _verdict(mine: Sequence[float], rest: Sequence[float], needed: float) -> str:
    """How a group did: `better`, `worse` or `same`, or why that can't be said (`early`, `most`).

    A rank test (Mann-Whitney U), so one huge video can't make a whole group look good.
    """
    n, m = len(mine), len(rest)
    if n < MIN_GROUP:
        return "early"
    if m < MIN_GROUP:
        return "most"  # nearly every post is in this group, so there's nothing to compare it with
    wins = sum((a > b) + 0.5 * (a == b) for a in mine for b in rest)
    z = (wins - n * m / 2) / (n * m * (n + m + 1) / 12) ** 0.5
    return "better" if z >= needed else "worse" if z <= -needed else "same"
