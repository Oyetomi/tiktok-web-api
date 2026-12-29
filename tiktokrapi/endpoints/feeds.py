"""Sans-I/O endpoint specs for feeds, video metadata, media candidate selection, and subtitles."""
from __future__ import annotations

import re
from typing import Any

from .. import exceptions
from ..extractors import extract_video, extract_videos
from ..types import SubtitleInfo, Video
from . import RequestSpec

_VTT_TIME_RE = re.compile(r"^\d{2}:\d{2}:\d{2}\.\d{3}\s*-->\s*\d{2}:\d{2}:\d{2}\.\d{3}")


def parse_webvtt_transcript(vtt: str) -> str:
    """Strip WebVTT headers, cue numbers, and timestamps into clean plain-text transcript."""
    lines: list[str] = []
    for raw_line in vtt.splitlines():
        ln = raw_line.strip()
        if not ln or ln.upper().startswith("WEBVTT") or _VTT_TIME_RE.match(ln) or ln.isdigit():
            continue
        if not lines or lines[-1] != ln:
            lines.append(ln)
    return " ".join(lines)


def build_fyp(*, count: int = 6) -> RequestSpec:
    return RequestSpec(
        path="/api/recommend/item_list/",
        params={
            "count": count,
            "coverFormat": 2,
            "isNonPersonalized": "false",
            "pullType": 1,
            "vv_count": 0,
            "vv_count_fyp": 0,
            "video_encoding": "dash",
            "showAds": "true",
            "showAboutThisAd": "true",
        },
        from_page="fyp",
    )


def build_preload(*, count: int = 3) -> RequestSpec:
    return RequestSpec(
        path="/api/preload/item_list/",
        params={"count": count, "coverFormat": 2, "video_encoding": "dash"},
        from_page="fyp",
    )


def build_following_feed(*, count: int = 12) -> RequestSpec:
    return RequestSpec(
        path="/api/follow/feed/",
        params={"count": count, "coverFormat": 2},
        from_page="following",
    )


def build_related(video_id: str, *, count: int = 16) -> RequestSpec:
    return RequestSpec(
        path="/api/related/item_list/",
        params={"itemID": video_id, "count": count, "coverFormat": 2},
        from_page="video",
    )


def parse_video_list(data: dict[str, Any]) -> list[Video]:
    return extract_videos(data.get("itemList") or [])


def build_video_info(video_id: str) -> RequestSpec:
    return RequestSpec(
        path="/api/item/detail/",
        params={"itemId": video_id},
        from_page="video",
    )


def parse_video_info(data: dict[str, Any], *, video_id: str = "") -> Video:
    item = (data.get("itemInfo") or {}).get("itemStruct")
    if not item:
        msg = str(
            data.get("statusMsg") or data.get("status_msg") or f"video {video_id} not found"
        )
        if "private" in msg.lower():
            raise exceptions.PrivateAccount(msg)
        raise exceptions.NotFound(msg)
    return extract_video(item)


def select_video_download_urls(video: Video) -> list[str]:
    """Return ordered candidate MP4 download URLs, preferring `/aweme/v1/play/` links first."""
    candidates: list[str] = []
    if video.video:
        for u in video.video.play_urls:
            if u and u not in candidates:
                candidates.append(u)
        for opt_u in (video.video.play_addr, video.video.download_addr):
            if opt_u and opt_u not in candidates:
                candidates.append(opt_u)
    if not candidates:
        raise exceptions.InvalidResponse(f"video {video.id} has no downloadable video URLs")
    candidates.sort(key=lambda u: 0 if "/aweme/v1/play/" in u else 1)
    return candidates


def select_subtitle(video: Video, *, language: str | None = None) -> SubtitleInfo:
    subs = video.video.subtitles if video.video else []
    if not subs:
        raise exceptions.NotFound(f"video {video.id} has no subtitles")
    if language:
        lang_low = language.lower()
        for s in subs:
            if s.language.lower().startswith(lang_low):
                return s
    return subs[0]
