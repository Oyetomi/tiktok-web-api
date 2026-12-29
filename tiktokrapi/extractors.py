"""Raw JSON → typed model adapters."""
from __future__ import annotations

from typing import Any

from .types import (
    Comment,
    Hashtag,
    Music,
    SubtitleInfo,
    User,
    UserStats,
    Video,
    VideoMeta,
    VideoStats,
)


def _extract_avatar_url(value: Any) -> str | None:
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        urls = value.get("url_list")
        if isinstance(urls, list) and urls and isinstance(urls[0], str):
            return urls[0]
        return None
    return None


def extract_user(data: dict[str, Any]) -> User:
    # Handles /api/user/detail/, inline-author, and /api/comment/list/ shapes
    user_dict = data.get("user", data)
    stats_dict = data.get("stats") or data.get("statsV2")
    payload = {**user_dict}
    if "id" not in payload and "uid" in payload:
        payload["id"] = str(payload["uid"])
    for key in (
        "avatar_thumb",
        "avatarThumb",
        "avatar_medium",
        "avatarMedium",
        "avatar_larger",
        "avatarLarger",
    ):
        if key in payload and not isinstance(payload[key], str):
            payload[key] = _extract_avatar_url(payload[key])
    if stats_dict:
        payload["stats"] = UserStats.model_validate(stats_dict)
    elif any(k in payload for k in ("follower_count", "following_count", "total_favorited", "aweme_count")):
        payload["stats"] = UserStats(
            follower_count=int(payload.get("follower_count") or 0),
            following_count=int(payload.get("following_count") or 0),
            heart_count=int(payload.get("total_favorited") or 0),
            video_count=int(payload.get("aweme_count") or 0),
        )
    return User.model_validate(payload)


def extract_video(data: dict[str, Any]) -> Video:
    payload = dict(data)
    if "author" in data and isinstance(data["author"], dict):
        payload["author"] = extract_user(data["author"])
    if "music" in data and isinstance(data["music"], dict):
        payload["music"] = Music.model_validate(data["music"])
    if "video" in data and isinstance(data["video"], dict):
        vdict = dict(data["video"])
        urls: list[str] = []
        for bi in vdict.get("bitrateInfo") or []:
            if isinstance(bi, dict):
                play_obj = bi.get("PlayAddr") or {}
                if isinstance(play_obj, dict):
                    for u in play_obj.get("UrlList") or []:
                        if isinstance(u, str) and u and u not in urls:
                            urls.append(u)
        for key in ("playAddr", "downloadAddr"):
            u = vdict.get(key)
            if isinstance(u, str) and u and u not in urls:
                urls.append(u)
        vdict["play_urls"] = urls
        subs = []
        for si in vdict.get("subtitleInfos") or []:
            if isinstance(si, dict) and si.get("Url"):
                subs.append(SubtitleInfo.model_validate(si))
        vdict["subtitles"] = subs
        payload["video"] = VideoMeta.model_validate(vdict)
    if "imagePost" in data and isinstance(data["imagePost"], dict):
        ip = data["imagePost"]
        img_urls: list[str] = []
        for img in ip.get("images") or []:
            if isinstance(img, dict):
                u_list = (img.get("imageURL") or {}).get("urlList") or []
                if isinstance(u_list, list) and u_list and isinstance(u_list[0], str):
                    img_urls.append(u_list[0])
        payload["images"] = img_urls
        if isinstance(ip.get("title"), str):
            payload["image_title"] = ip["title"]
    if "stats" in data and isinstance(data["stats"], dict):
        payload["stats"] = VideoStats.model_validate(data["stats"])
    if "challenges" in data:
        # Normalize: challenges use "title" field, hashtags use "hashtagName"
        normalized = []
        for h in data["challenges"]:
            d = dict(h)
            if "hashtagName" not in d and "title" in d:
                d["hashtagName"] = d["title"]
            normalized.append(d)
        payload["hashtags"] = [Hashtag.model_validate(h) for h in normalized]
    return Video.model_validate(payload)


def extract_videos(items: list[dict[str, Any]]) -> list[Video]:
    return [extract_video(it) for it in items if it]


def extract_comment(data: dict[str, Any]) -> Comment:
    payload = dict(data)
    if "user" in data and isinstance(data["user"], dict):
        payload["user"] = extract_user(data["user"])
    return Comment.model_validate(payload)
