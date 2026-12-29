"""User-related endpoints."""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

from ..extractors import extract_user, extract_videos
from ..types import User, Video

if TYPE_CHECKING:
    from .. import Client


class UserMixin:
    self: Client

    def user_detail(self, *, unique_id: str | None = None, sec_uid: str | None = None) -> User:
        """Fetch full user profile by username or secUid."""
        params = {}
        if unique_id:
            params["uniqueId"] = unique_id
        if sec_uid:
            params["secUid"] = sec_uid
        if not params:
            raise ValueError("provide unique_id or sec_uid")
        data = self.http.request("/api/user/detail/", params=params, from_page="user")
        return extract_user(data["userInfo"])

    def user_posts(
        self,
        sec_uid: str,
        *,
        count: int = 16,
        cursor: int = 0,
    ) -> tuple[list[Video], int, bool]:
        """List a user's videos. Returns (videos, next_cursor, has_more)."""
        params = {
            "secUid": sec_uid,
            "count": count,
            "cursor": cursor,
            "coverFormat": 2,
            "language": "en-GB",
            "needPinnedItemIds": "true",
            "post_item_list_request_type": 0,
            "video_encoding": "dash",
        }
        data = self.http.request("/api/post/item_list/", params=params, from_page="user")
        return (
            extract_videos(data.get("itemList", [])),
            int(data.get("cursor", 0)),
            bool(data.get("hasMore", False)),
        )

    def user_reposts(
        self,
        sec_uid: str,
        *,
        count: int = 30,
        cursor: int = 0,
    ) -> tuple[list[Video], int, bool]:
        params = {
            "secUid": sec_uid,
            "count": count,
            "cursor": cursor,
            "coverFormat": 2,
        }
        data = self.http.request("/api/repost/item_list/", params=params, from_page="user")
        return (
            extract_videos(data.get("itemList", [])),
            int(data.get("cursor", 0)),
            bool(data.get("hasMore", False)),
        )

    def user_liked(
        self,
        sec_uid: str,
        *,
        count: int = 30,
        cursor: int = 0,
    ) -> tuple[list[Video], int, bool]:
        """List a user's liked videos (if public or self). Returns (videos, next_cursor, has_more)."""
        params = {
            "secUid": sec_uid,
            "count": count,
            "cursor": cursor,
            "coverFormat": 2,
        }
        data = self.http.request("/api/favorite/item_list/", params=params, from_page="user")
        return (
            extract_videos(data.get("itemList", [])),
            int(data.get("cursor", 0)),
            bool(data.get("hasMore", False)),
        )

    def user_playlists(
        self,
        sec_uid: str,
        *,
        count: int = 20,
        cursor: int = 0,
    ) -> dict[str, Any]:
        """List a user's playlists."""
        return self.http.request(
            "/api/user/playlist/",
            params={"secUid": sec_uid, "count": count, "cursor": cursor},
            from_page="user",
        )

    def user_followers(
        self,
        sec_uid: str,
        *,
        count: int = 30,
        min_cursor: int = 0,
        max_cursor: int = 0,
    ) -> tuple[list[User], int, int, bool]:
        """List a user's followers (`scene=67`). Returns (users, min_cursor, max_cursor, has_more)."""
        data = self.http.request(
            "/api/user/list/",
            params={
                "secUid": sec_uid,
                "count": count,
                "minCursor": min_cursor,
                "maxCursor": max_cursor,
                "scene": 67,
            },
            from_page="user",
        )
        users = [extract_user(u) for u in (data.get("userList") or []) if u]
        return (
            users,
            int(data.get("minCursor", 0)),
            int(data.get("maxCursor", 0)),
            bool(data.get("hasMore", False)),
        )

    def user_following(
        self,
        sec_uid: str,
        *,
        count: int = 30,
        min_cursor: int = 0,
        max_cursor: int = 0,
    ) -> tuple[list[User], int, int, bool]:
        """List accounts a user follows (`scene=21`). Returns (users, min_cursor, max_cursor, has_more)."""
        data = self.http.request(
            "/api/user/list/",
            params={
                "secUid": sec_uid,
                "count": count,
                "minCursor": min_cursor,
                "maxCursor": max_cursor,
                "scene": 21,
            },
            from_page="user",
        )
        users = [extract_user(u) for u in (data.get("userList") or []) if u]
        return (
            users,
            int(data.get("minCursor", 0)),
            int(data.get("maxCursor", 0)),
            bool(data.get("hasMore", False)),
        )

    def notifications(self, *, group_list: str = '[{"count":20,"is_mark_read":0,"group":599,"max_time":0,"min_time":0}]') -> dict[str, Any]:
        """Fetch logged-in account notifications via /api/notice/multi/."""
        return self.http.request(
            "/api/notice/multi/",
            params={"group_list": group_list},
            from_page="fyp",
        )

    def account_settings(self) -> dict[str, Any]:
        """Fetch logged-in account settings via /api/user/settings/."""
        return self.http.request(
            "/api/user/settings/",
            params={"enable_v2": "true"},
            from_page="fyp",
        )
