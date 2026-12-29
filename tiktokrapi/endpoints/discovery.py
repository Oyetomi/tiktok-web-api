"""Sans-I/O endpoint specs for search, hashtags (challenges), and music (sounds)."""
from __future__ import annotations

import json
from typing import Any

from .. import exceptions
from ..extractors import (
    extract_effect,
    extract_explore_categories,
    extract_hashtag_detail,
    extract_search_suggestions,
    extract_user,
    extract_videos,
)
from ..types import Effect, ExploreCategory, HashtagDetail, Music, SearchSuggestion, User, Video
from . import RequestSpec

# TikTok feature-flag blob — sent as URL-encoded JSON. Static across sessions.
WEB_SEARCH_CODE = json.dumps(
    {
        "tiktok": {
            "client_params_x": {
                "search_engine": {
                    "ies_mt_user_live_video_card_use_libra": 1,
                    "mt_search_general_user_live_card": 1,
                }
            },
            "search_server": {},
        }
    },
    separators=(",", ":"),
)


def build_search_general(keyword: str, *, cursor: int = 0, count: int = 12) -> RequestSpec:
    return RequestSpec(
        path="/api/search/general/full/",
        params={
            "keyword": keyword,
            "cursor": cursor,
            "offset": cursor,
            "count": count,
            "device_type": "web_h265",
            "is_non_personalized_search": 0,
            "web_search_code": WEB_SEARCH_CODE,
        },
        from_page="search",
    )


def parse_search_videos_page(data: dict[str, Any]) -> tuple[list[Video], int, bool]:
    raw_items = [
        entry["item"]
        for entry in (data.get("data") or [])
        if isinstance(entry, dict) and isinstance(entry.get("item"), dict)
    ]
    return (
        extract_videos(raw_items),
        int(data.get("cursor") or 0),
        bool(data.get("has_more", 0)),
    )


def build_search_users(keyword: str, *, cursor: int = 0, count: int = 12) -> RequestSpec:
    return RequestSpec(
        path="/api/search/user/full/",
        params={
            "keyword": keyword,
            "cursor": cursor,
            "offset": cursor,
            "count": count,
            "device_type": "web_h265",
            "is_non_personalized_search": 0,
            "web_search_code": WEB_SEARCH_CODE,
        },
        from_page="search",
    )


def parse_search_users_page(data: dict[str, Any]) -> tuple[list[User], int, bool]:
    users: list[User] = []
    for entry in data.get("user_list") or []:
        if isinstance(entry, dict) and isinstance(entry.get("user_info"), dict):
            users.append(extract_user(entry["user_info"]))
    return users, int(data.get("cursor") or 0), bool(data.get("has_more", 0))


def build_hashtag_detail(name: str) -> RequestSpec:
    return RequestSpec(
        path="/api/challenge/detail/",
        params={"challengeName": name.strip().lstrip("#")},
        from_page="hashtag",
    )


def parse_hashtag_info(data: dict[str, Any], *, name: str = "") -> HashtagDetail:
    info = data.get("challengeInfo")
    if not info or not (isinstance(info, dict) and info.get("challenge")):
        msg = data.get("statusMsg") or data.get("status_msg") or f"hashtag {name!r} not found"
        raise exceptions.NotFound(str(msg))
    return extract_hashtag_detail(data)


def extract_challenge_id(data: dict[str, Any], *, raw_name: str = "") -> str:
    resolved = str((data.get("challengeInfo") or {}).get("challenge", {}).get("id") or "")
    if not resolved:
        raise exceptions.NotFound(f"hashtag {raw_name!r} not found")
    return resolved


def build_hashtag_videos(challenge_id: str, *, count: int = 30, cursor: int = 0) -> RequestSpec:
    return RequestSpec(
        path="/api/challenge/item_list/",
        params={"challengeID": challenge_id, "count": count, "cursor": cursor},
        from_page="hashtag",
    )


def build_music_detail(music_id: str, *, language: str = "en") -> RequestSpec:
    return RequestSpec(
        path="/api/music/detail/",
        params={"musicId": music_id, "language": language},
        from_page="music",
    )


def parse_music_info(data: dict[str, Any], *, music_id: str = "") -> Music:
    raw = (data.get("musicInfo") or {}).get("music")
    if not raw:
        msg = data.get("statusMsg") or data.get("status_msg") or f"music {music_id} not found"
        raise exceptions.NotFound(str(msg))
    return Music.model_validate(raw)


def build_music_videos(music_id: str, *, count: int = 30, cursor: int = 0) -> RequestSpec:
    return RequestSpec(
        path="/api/music/item_list/",
        params={"musicID": music_id, "count": count, "cursor": cursor},
        from_page="music",
    )


def build_effect_detail(effect_id: str) -> RequestSpec:
    """An effect and who made it. Its usage count is unreliable: see `build_effect_totals`."""
    return RequestSpec(path="/api/sticker/detail/", params={"stickerId": effect_id}, from_page="effect")


def build_effect_totals(effect_id: str) -> RequestSpec:
    """Exact totals for an effect. It answers unknown IDs with "server unavailable"."""
    return RequestSpec(path="/api/effect/detail/", params={"sticker_ids": effect_id}, from_page="effect")


def parse_effect_info(about: dict[str, Any], *, effect_id: str) -> Effect:
    if not (about.get("stickerInfo") or {}).get("sticker"):
        raise exceptions.NotFound(f"effect {effect_id} not found")
    return extract_effect(about)


def build_effect_videos(effect_id: str, *, count: int = 20, cursor: int = 0) -> RequestSpec:
    return RequestSpec(
        path="/api/effect/item/list/",
        params={"sticker_id": effect_id, "count": count, "cursor": cursor},
        from_page="effect",
    )


def parse_effect_videos_page(data: dict[str, Any]) -> tuple[list[Video], int, bool]:
    return (
        extract_videos(data.get("aweme_list") or []),
        int(data.get("cursor") or 0),
        bool(data.get("has_more", False)),
    )


def build_explore_categories() -> RequestSpec:
    """List TikTok Explore categories (`/api/explore/category_list/`, live-verified 2026-12-29)."""
    return RequestSpec(path="/api/explore/category_list/", params={}, from_page="explore")


def parse_explore_categories(data: dict[str, Any]) -> list[ExploreCategory]:
    return extract_explore_categories(data)


def build_explore_videos(*, category_type: int = 120, count: int = 16) -> RequestSpec:
    """Fetch Explore feed videos (`/api/explore/item_list/`, default `120` = All)."""
    return RequestSpec(
        path="/api/explore/item_list/",
        params={"categoryType": category_type, "count": count},
        from_page="explore",
    )


def parse_explore_videos(data: dict[str, Any]) -> tuple[list[Video], bool]:
    return extract_videos(data.get("itemList") or []), bool(data.get("hasMore", False))


def build_search_suggest(keyword: str) -> RequestSpec:
    """Fetch search autocomplete suggestions (`/api/search/general/preview/`, live-verified 2026-12-29)."""
    return RequestSpec(
        path="/api/search/general/preview/",
        params={"keyword": keyword},
        from_page="search",
    )


def parse_search_suggest(data: dict[str, Any]) -> list[SearchSuggestion]:
    return extract_search_suggestions(data)


def build_playlist_videos(mix_id: str, *, count: int = 30, cursor: int = 0) -> RequestSpec:
    """List videos inside a TikTok playlist (`/api/mix/item_list/`, live-verified 2026-12-29)."""
    return RequestSpec(
        path="/api/mix/item_list/",
        params={"mixId": str(mix_id).strip(), "count": count, "cursor": cursor},
        from_page="user",
    )
