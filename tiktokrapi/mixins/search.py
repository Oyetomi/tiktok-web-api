"""Search endpoints (raw and typed)."""
from __future__ import annotations

import json
from collections.abc import Iterator
from typing import TYPE_CHECKING

from ..extractors import extract_user, extract_videos
from ..types import User, Video

if TYPE_CHECKING:
    from .. import Client


# TikTok feature-flag blob — sent as URL-encoded JSON. Static across sessions.
_WEB_SEARCH_CODE = json.dumps({
    "tiktok": {
        "client_params_x": {
            "search_engine": {
                "ies_mt_user_live_video_card_use_libra": 1,
                "mt_search_general_user_live_card": 1,
            }
        },
        "search_server": {},
    }
}, separators=(",", ":"))


class SearchMixin:
    self: Client

    def search(self, keyword: str, *, cursor: int = 0, count: int = 12) -> dict:
        """General search raw JSON (videos + users + sounds + hashtags)."""
        return self.http.request(
            "/api/search/general/full/",
            params={
                "keyword": keyword,
                "cursor": cursor,
                "offset": cursor,
                "count": count,
                "device_type": "web_h265",
                "is_non_personalized_search": 0,
                "web_search_code": _WEB_SEARCH_CODE,
            },
            from_page="search",
        )

    def search_videos(
        self, keyword: str, *, cursor: int = 0, count: int = 12
    ) -> tuple[list[Video], int, bool]:
        """Search videos and return typed `(videos, next_cursor, has_more)`."""
        data = self.search(keyword, cursor=cursor, count=count)
        raw_items = [
            entry["item"]
            for entry in (data.get("data") or [])
            if isinstance(entry, dict) and isinstance(entry.get("item"), dict)
        ]
        return (
            extract_videos(raw_items),
            int(data.get("cursor", 0)),
            bool(data.get("has_more", 0)),
        )

    def iter_search_videos(
        self, keyword: str, *, amount: int = 0, page_size: int = 12
    ) -> Iterator[Video]:
        """Auto-paginating iterator over search results (`amount=0` iterates until exhausted)."""
        cursor = 0
        yielded = 0
        while True:
            videos, cursor, has_more = self.search_videos(
                keyword, cursor=cursor, count=page_size
            )
            if not videos:
                break
            for v in videos:
                yield v
                yielded += 1
                if amount and yielded >= amount:
                    return
            if not has_more:
                break

    def search_users(self, keyword: str, *, cursor: int = 0, count: int = 12) -> dict:
        """User search raw JSON."""
        return self.http.request(
            "/api/search/user/full/",
            params={
                "keyword": keyword,
                "cursor": cursor,
                "offset": cursor,
                "count": count,
                "device_type": "web_h265",
                "is_non_personalized_search": 0,
                "web_search_code": _WEB_SEARCH_CODE,
            },
            from_page="search",
        )

    def search_users_typed(
        self, keyword: str, *, cursor: int = 0, count: int = 12
    ) -> tuple[list[User], int, bool]:
        """Search users and return typed `(users, next_cursor, has_more)`."""
        data = self.search_users(keyword, cursor=cursor, count=count)
        users: list[User] = []
        for entry in data.get("user_list") or []:
            if isinstance(entry, dict) and isinstance(entry.get("user_info"), dict):
                users.append(extract_user(entry["user_info"]))
        return users, int(data.get("cursor", 0)), bool(data.get("has_more", 0))
