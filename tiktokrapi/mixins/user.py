"""User-related endpoints, username resolution, and auto-paginating iterators."""
from __future__ import annotations

from collections.abc import Iterator
from typing import TYPE_CHECKING, Any

from .. import exceptions
from ..extractors import extract_user, extract_videos
from ..types import User, Video

if TYPE_CHECKING:
    from .. import Client


class UserMixin:
    self: Client

    def _resolve_sec_uid(self, user_or_sec_uid: str) -> str:
        """Accept either a TikTok `secUid` (`MS4wLj...`) or a `@username` / handle."""
        s = user_or_sec_uid.strip().lstrip("@")
        if not s:
            raise ValueError("provide a username or sec_uid")
        if s.startswith("MS4wLj"):
            return s
        cache: dict[str, str] = getattr(self, "_sec_uid_cache", None)  # type: ignore[assignment]
        if cache is None:
            cache = {}
            self._sec_uid_cache = cache  # type: ignore[attr-defined]
        key = s.lower()
        if key not in cache:
            user = self.user_detail(unique_id=s)
            cache[key] = user.sec_uid
        return cache[key]

    def user_id_from_username(self, username: str) -> str:
        """Resolve numeric `user_id` from a TikTok handle (instagrapi-style helper)."""
        return self.user_detail(unique_id=username.strip().lstrip("@")).id

    def user_sec_uid(self, username: str) -> str:
        """Resolve `sec_uid` from a TikTok handle (cached per Client)."""
        return self._resolve_sec_uid(username)

    def me(self) -> User:
        """Fetch the logged-in account's own typed `User` profile."""
        data = (self.account_info().get("data") or {})
        sec_uid = data.get("sec_user_id")
        username = data.get("username")
        if not sec_uid and not username:
            raise exceptions.AuthError("Not logged in — account_info returned no user")
        return self.user_detail(unique_id=username, sec_uid=sec_uid)

    def user_info_by_username(self, username: str) -> User:
        """instagrapi-style alias for `user_detail(unique_id=username)`."""
        return self.user_detail(unique_id=username)

    def user_stories(
        self,
        user_id_or_username: str,
        *,
        count: int = 10,
        cursor: int = 0,
    ) -> dict[str, Any]:
        """Fetch active stories for a user via `/api/story/item_list/` (accepts numeric user_id or @username)."""
        s = user_id_or_username.strip().lstrip("@")
        author_id = s if s.isdigit() else self.user_id_from_username(s)
        return self.http.request(
            "/api/story/item_list/",
            params={
                "authorId": author_id,
                "count": count,
                "cursor": cursor,
                "loadBackward": "false",
            },
            from_page="user",
        )

    def user_detail(self, *, unique_id: str | None = None, sec_uid: str | None = None) -> User:
        """Fetch full user profile by username or secUid."""
        params: dict[str, str] = {}
        if unique_id:
            params["uniqueId"] = unique_id.strip().lstrip("@")
        if sec_uid:
            params["secUid"] = sec_uid
        if not params:
            raise ValueError("provide unique_id or sec_uid")
        data = self.http.request("/api/user/detail/", params=params, from_page="user")
        user_info = data.get("userInfo")
        if not user_info:
            msg = data.get("statusMsg") or data.get("status_msg") or "user not found"
            raise exceptions.NotFound(str(msg))
        return extract_user(user_info)

    def _user_posts_creator_fallback(
        self,
        resolved_sec_uid: str,
        *,
        count: int,
        cursor: int,
    ) -> tuple[list[Video], int, bool]:
        """Fallback post list via `/api/creator/item_list/` (cursor is epoch ms)."""
        params = {
            "secUid": resolved_sec_uid,
            "count": count,
            "cursor": cursor,
            "type": 1,
            "language": self.device.app_language.split("-")[0] or "en",
        }
        data = self.http.request("/api/creator/item_list/", params=params, from_page="user")
        videos = extract_videos(data.get("itemList") or [])
        next_cursor = int(data.get("cursor") or 0)
        if not next_cursor and videos and videos[-1].create_time:
            next_cursor = videos[-1].create_time * 1000
        has_more = bool(data.get("hasMore") or data.get("hasMorePrevious", False))
        return videos, next_cursor, has_more

    def user_posts(
        self,
        sec_uid: str,
        *,
        count: int = 16,
        cursor: int = 0,
    ) -> tuple[list[Video], int, bool]:
        """List a user's videos (accepts `sec_uid` or `@username`). Returns (videos, next_cursor, has_more).

        Automatically falls back to `/api/creator/item_list/` if `/api/post/item_list/`
        is soft-throttled (`SignatureError` / `RateLimited`).
        """
        resolved = self._resolve_sec_uid(sec_uid)
        params = {
            "secUid": resolved,
            "count": count,
            "cursor": cursor,
            "coverFormat": 2,
            "language": self.device.app_language,
            "needPinnedItemIds": "true",
            "post_item_list_request_type": 0,
            "video_encoding": "dash",
        }
        try:
            data = self.http.request("/api/post/item_list/", params=params, from_page="user")
        except (exceptions.SignatureError, exceptions.RateLimited):
            return self._user_posts_creator_fallback(resolved, count=count, cursor=cursor)
        return (
            extract_videos(data.get("itemList", [])),
            int(data.get("cursor", 0)),
            bool(data.get("hasMore", False)),
        )

    def iter_user_posts(
        self, user_or_sec_uid: str, *, amount: int = 0, page_size: int = 30
    ) -> Iterator[Video]:
        """Auto-paginating iterator over a user's videos (`amount=0` fetches all)."""
        sec_uid = self._resolve_sec_uid(user_or_sec_uid)
        cursor = 0
        yielded = 0
        while True:
            videos, cursor, has_more = self.user_posts(sec_uid, count=page_size, cursor=cursor)
            if not videos:
                break
            for v in videos:
                yield v
                yielded += 1
                if amount and yielded >= amount:
                    return
            if not has_more:
                break

    def user_reposts(
        self,
        sec_uid: str,
        *,
        count: int = 30,
        cursor: int = 0,
    ) -> tuple[list[Video], int, bool]:
        resolved = self._resolve_sec_uid(sec_uid)
        params = {
            "secUid": resolved,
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
        """List a user's liked videos (if public or self). Accepts `sec_uid` or `@username`."""
        resolved = self._resolve_sec_uid(sec_uid)
        params = {
            "secUid": resolved,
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

    def user_saved(
        self,
        sec_uid: str | None = None,
        *,
        count: int = 30,
        cursor: int = 0,
    ) -> tuple[list[Video], int, bool]:
        """List saved/bookmarked (collected) videos via `/api/user/collect/item_list/`.
        Defaults to the logged-in account when `sec_uid` is omitted."""
        if sec_uid:
            resolved = self._resolve_sec_uid(sec_uid)
        else:
            me_data = (self.account_info().get("data") or {})
            resolved = str(me_data.get("sec_user_id") or "")
            if not resolved:
                raise exceptions.AuthError("Provide sec_uid or log in first")
        data = self.http.request(
            "/api/user/collect/item_list/",
            params={"secUid": resolved, "count": count, "cursor": cursor},
            from_page="user",
        )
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
        """List a user's playlists (accepts `sec_uid` or `@username`)."""
        resolved = self._resolve_sec_uid(sec_uid)
        return self.http.request(
            "/api/user/playlist/",
            params={"secUid": resolved, "count": count, "cursor": cursor},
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
        """List a user's followers (`scene=67`). Accepts `sec_uid` or `@username`."""
        resolved = self._resolve_sec_uid(sec_uid)
        data = self.http.request(
            "/api/user/list/",
            params={
                "secUid": resolved,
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
        """List accounts a user follows (`scene=21`). Accepts `sec_uid` or `@username`."""
        resolved = self._resolve_sec_uid(sec_uid)
        data = self.http.request(
            "/api/user/list/",
            params={
                "secUid": resolved,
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

    def notifications(
        self,
        *,
        group_list: str = '[{"count":20,"is_mark_read":0,"group":599,"max_time":0,"min_time":0}]',
    ) -> dict[str, Any]:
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
