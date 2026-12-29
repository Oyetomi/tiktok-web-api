"""User-related endpoints, bounded username resolution cache, and auto-paginating iterators."""
from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from .. import config, exceptions
from ..cache import TTLCache
from ..endpoints import discovery as ep_discovery
from ..endpoints import hydration as ep_hydration
from ..endpoints import users as ep_users
from ..pagination import paginate, paginate_dual_cursor
from ..types import Playlist, User, Video
from ._base import _ClientMixinBase, exec_spec


def _item_key(item: Any) -> Any:
    return getattr(item, "id", item)


class UserMixin(_ClientMixinBase):
    def _get_sec_uid_cache(self) -> TTLCache[str, str]:
        cache: TTLCache[str, str] | None = getattr(self, "_sec_uid_cache", None)
        if not isinstance(cache, TTLCache):
            cache = TTLCache(maxsize=512, ttl=3600.0)
            self._sec_uid_cache = cache
        return cache

    def _get_uid_cache(self) -> TTLCache[str, str]:
        cache: TTLCache[str, str] | None = getattr(self, "_uid_cache", None)
        if not isinstance(cache, TTLCache):
            cache = TTLCache(maxsize=512, ttl=3600.0)
            self._uid_cache = cache
        return cache

    def _resolve_sec_uid(self, user_or_sec_uid: str) -> str:
        """Accept either a TikTok `secUid` (`MS4wLj...`) or a `@username` / handle."""
        s = user_or_sec_uid.strip().lstrip("@")
        if not s:
            raise ValueError("provide a username or sec_uid")
        if s.startswith("MS4wLj"):
            return s
        cache = self._get_sec_uid_cache()
        key = s.lower()
        cached = cache.get(key)
        if cached is not None:
            return cached
        user = self.user_detail(unique_id=s)
        cache.set(key, user.sec_uid)
        if user.id and user.sec_uid:
            self._get_uid_cache().set(user.sec_uid, user.id)
        return user.sec_uid

    def _resolve_numeric_user_id(self, user_or_sec_uid: str) -> str:
        s = user_or_sec_uid.strip().lstrip("@")
        if not s:
            raise ValueError("provide a username, user_id, or sec_uid")
        if s.isdigit():
            return s
        uid_cache = self._get_uid_cache()
        cached = uid_cache.get(s)
        if cached:
            return cached
        if s.startswith("MS4wLj"):
            try:
                u = self.user_detail(sec_uid=s)
                if u.id:
                    uid_cache.set(s, u.id)
                    return u.id
            except Exception:
                pass
            me_data = self.account_info().get("data") or {}
            if me_data.get("sec_user_id") == s and me_data.get("user_id_str"):
                uid = str(me_data["user_id_str"])
                uid_cache.set(s, uid)
                return uid
            raise exceptions.NotFound(
                "Could not resolve numeric user_id from sec_uid; pass @username or numeric user_id"
            )
        user = self.user_detail(unique_id=s)
        if user.sec_uid:
            self._get_sec_uid_cache().set(s.lower(), user.sec_uid)
            uid_cache.set(user.sec_uid, user.id)
        return user.id

    def user_id_from_username(self, username: str) -> str:
        """Resolve numeric `user_id` from a TikTok handle (instagrapi-style helper)."""
        return self.user_detail(unique_id=username.strip().lstrip("@")).id

    def user_sec_uid(self, username: str) -> str:
        """Resolve `sec_uid` from a TikTok handle (TTL-cached per Client)."""
        return self._resolve_sec_uid(username)

    def me(self) -> User:
        """Fetch the logged-in account's own typed `User` profile."""
        data = self.account_info().get("data") or {}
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
        return exec_spec(
            self.http, ep_users.build_user_stories(author_id, count=count, cursor=cursor)
        )

    def user_detail(self, *, unique_id: str | None = None, sec_uid: str | None = None) -> User:
        """Fetch full user profile by username or secUid (with HTML hydration fallback)."""
        try:
            data = exec_spec(
                self.http, ep_users.build_user_detail(unique_id=unique_id, sec_uid=sec_uid)
            )
            return ep_users.parse_user_detail(data)
        except (exceptions.InvalidResponse, exceptions.SignatureError, exceptions.RateLimited) as api_err:
            if not unique_id or not hasattr(self.http, "raw_request"):
                raise
            try:
                r = self.http.raw_request(
                    "GET",
                    ep_hydration.user_profile_html_url(unique_id),
                    headers={"User-Agent": self.ua, "Accept": "text/html"},
                    timeout=config.DEFAULT_TIMEOUT,
                )
                return ep_hydration.parse_user_detail_html(r.text, unique_id=unique_id)
            except (exceptions.NotFound, exceptions.PrivateAccount):
                raise
            except Exception:
                raise api_err from None

    def _user_posts_creator_fallback(
        self,
        resolved_sec_uid: str,
        *,
        count: int,
        cursor: int,
    ) -> tuple[list[Video], int, bool]:
        """Fallback post list via `/api/creator/item_list/` (cursor is epoch ms)."""
        data = exec_spec(
            self.http,
            ep_users.build_user_posts_creator_fallback(
                resolved_sec_uid,
                count=count,
                cursor=cursor,
                app_language=self.device.app_language,
            ),
        )
        return ep_users.parse_creator_fallback_page(data)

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
        spec = ep_users.build_user_posts(
            resolved, count=count, cursor=cursor, app_language=self.device.app_language
        )
        try:
            data = exec_spec(self.http, spec)
        except (exceptions.SignatureError, exceptions.RateLimited):
            return self._user_posts_creator_fallback(resolved, count=count, cursor=cursor)
        return ep_users.parse_video_list_page(data)

    def iter_user_posts(
        self,
        user_or_sec_uid: str,
        *,
        amount: int = 0,
        page_size: int = 30,
        max_pages: int | None = None,
    ) -> Iterator[Video]:
        """Auto-paginating iterator over a user's videos (`amount=0` fetches all)."""
        sec_uid = self._resolve_sec_uid(user_or_sec_uid)
        return paginate(
            lambda cur: self.user_posts(sec_uid, count=page_size, cursor=cur),
            amount=amount,
            max_pages=max_pages,
            key=_item_key,
        )

    def user_reposts(
        self,
        sec_uid: str,
        *,
        count: int = 30,
        cursor: int = 0,
    ) -> tuple[list[Video], int, bool]:
        """List a user's reposted videos (accepts `@username`, `sec_uid`, or numeric `user_id`).

        Automatically falls back to `/tiktok/v1/upvote/item/list` (live-verified 2026-12-29)
        if `/api/repost/item_list/` is soft-throttled (`SignatureError` / `RateLimited`).
        """
        raw_arg = sec_uid.strip().lstrip("@")
        if raw_arg.isdigit():
            return self.user_upvotes(raw_arg, offset=cursor, count=count)
        resolved = self._resolve_sec_uid(sec_uid)
        try:
            data = exec_spec(
                self.http, ep_users.build_user_reposts(resolved, count=count, cursor=cursor)
            )
            return ep_users.parse_video_list_page(data)
        except (exceptions.SignatureError, exceptions.RateLimited):
            uid = self._resolve_numeric_user_id(resolved if resolved == raw_arg else raw_arg)
            return self.user_upvotes(uid, offset=cursor, count=count)

    def user_upvotes(
        self,
        user_id_or_username: str,
        *,
        offset: int = 0,
        count: int = 30,
        scene: int = 0,
    ) -> tuple[list[Video], int, bool]:
        """List a user's reposted videos directly via `/tiktok/v1/upvote/item/list` (live-verified)."""
        uid = self._resolve_numeric_user_id(user_id_or_username)
        data = exec_spec(
            self.http,
            ep_users.build_user_reposts_upvote_fallback(
                uid, count=count, offset=offset, scene=scene
            ),
        )
        return ep_users.parse_upvote_item_list_page(data, current_offset=offset)

    def video_reposters(
        self,
        aweme_id: str,
        *,
        cursor: int = 0,
        count: int = 20,
        scene: int = 0,
    ) -> tuple[list[User], int, bool]:
        """List users who reposted a video via `/tiktok/v1/upvote/list` (live-verified)."""
        s = str(aweme_id).strip()
        video_id = s if s.isdigit() else str(getattr(self, "resolve_video_id", lambda x: x)(s))
        data = exec_spec(
            self.http,
            ep_users.build_video_reposters(video_id, cursor=cursor, count=count, scene=scene),
        )
        return ep_users.parse_video_reposters_page(data)

    def iter_video_reposters(
        self,
        aweme_id: str,
        *,
        amount: int = 0,
        page_size: int = 20,
        max_pages: int | None = None,
    ) -> Iterator[User]:
        """Auto-paginating iterator over users who reposted a video."""
        return paginate(
            lambda cur: self.video_reposters(aweme_id, cursor=cur, count=page_size),
            amount=amount,
            max_pages=max_pages,
            key=_item_key,
        )

    def iter_user_reposts(
        self,
        user_or_sec_uid: str,
        *,
        amount: int = 0,
        page_size: int = 30,
        max_pages: int | None = None,
    ) -> Iterator[Video]:
        """Auto-paginating iterator over a user's reposted videos."""
        raw = user_or_sec_uid.strip().lstrip("@")
        target = raw if raw.isdigit() else self._resolve_sec_uid(user_or_sec_uid)
        return paginate(
            lambda cur: self.user_reposts(target, count=page_size, cursor=cur),
            amount=amount,
            max_pages=max_pages,
            key=_item_key,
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
        data = exec_spec(
            self.http, ep_users.build_user_liked(resolved, count=count, cursor=cursor)
        )
        return ep_users.parse_video_list_page(data)

    def iter_user_liked(
        self,
        user_or_sec_uid: str,
        *,
        amount: int = 0,
        page_size: int = 30,
        max_pages: int | None = None,
    ) -> Iterator[Video]:
        """Auto-paginating iterator over a user's liked videos."""
        sec_uid = self._resolve_sec_uid(user_or_sec_uid)
        return paginate(
            lambda cur: self.user_liked(sec_uid, count=page_size, cursor=cur),
            amount=amount,
            max_pages=max_pages,
            key=_item_key,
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
            me_data = self.account_info().get("data") or {}
            resolved = str(me_data.get("sec_user_id") or "")
            if not resolved:
                raise exceptions.AuthError("Provide sec_uid or log in first")
        data = exec_spec(
            self.http, ep_users.build_user_saved(resolved, count=count, cursor=cursor)
        )
        return ep_users.parse_video_list_page(data)

    def iter_user_saved(
        self,
        sec_uid: str | None = None,
        *,
        amount: int = 0,
        page_size: int = 30,
        max_pages: int | None = None,
    ) -> Iterator[Video]:
        """Auto-paginating iterator over saved/bookmarked videos."""
        resolved: str | None = self._resolve_sec_uid(sec_uid) if sec_uid else None
        if resolved is None:
            me_data = self.account_info().get("data") or {}
            resolved = str(me_data.get("sec_user_id") or "")
            if not resolved:
                raise exceptions.AuthError("Provide sec_uid or log in first")
        return paginate(
            lambda cur: self.user_saved(resolved, count=page_size, cursor=cur),
            amount=amount,
            max_pages=max_pages,
            key=_item_key,
        )

    def user_playlists(
        self,
        sec_uid: str,
        *,
        count: int = 20,
        cursor: int = 0,
    ) -> dict[str, Any]:
        """List a user's playlists raw JSON (accepts `sec_uid` or `@username`)."""
        resolved = self._resolve_sec_uid(sec_uid)
        return exec_spec(
            self.http, ep_users.build_user_playlists(resolved, count=count, cursor=cursor)
        )

    def user_playlists_typed(
        self,
        sec_uid: str,
        *,
        count: int = 20,
        cursor: int = 0,
    ) -> tuple[list[Playlist], int, bool]:
        """List a user's playlists as typed `Playlist` models."""
        data = self.user_playlists(sec_uid, count=count, cursor=cursor)
        return ep_users.parse_user_playlists_page(data)

    def iter_user_playlists(
        self,
        user_or_sec_uid: str,
        *,
        amount: int = 0,
        page_size: int = 20,
        max_pages: int | None = None,
    ) -> Iterator[Playlist]:
        """Auto-paginating iterator over a user's playlists."""
        sec_uid = self._resolve_sec_uid(user_or_sec_uid)
        return paginate(
            lambda cur: self.user_playlists_typed(sec_uid, count=page_size, cursor=cur),
            amount=amount,
            max_pages=max_pages,
            key=_item_key,
        )

    def playlist_videos(
        self,
        mix_id: str,
        *,
        count: int = 30,
        cursor: int = 0,
    ) -> tuple[list[Video], int, bool]:
        """List videos inside a playlist via `/api/mix/item_list/`."""
        data = exec_spec(
            self.http, ep_discovery.build_playlist_videos(mix_id, count=count, cursor=cursor)
        )
        return ep_users.parse_video_list_page(data)

    def iter_playlist_videos(
        self,
        mix_id: str,
        *,
        amount: int = 0,
        page_size: int = 30,
        max_pages: int | None = None,
    ) -> Iterator[Video]:
        """Auto-paginating iterator over videos inside a playlist."""
        return paginate(
            lambda cur: self.playlist_videos(mix_id, count=page_size, cursor=cur),
            amount=amount,
            max_pages=max_pages,
            key=_item_key,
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
        data = exec_spec(
            self.http,
            ep_users.build_user_list(
                resolved, scene=67, count=count, min_cursor=min_cursor, max_cursor=max_cursor
            ),
        )
        return ep_users.parse_user_list_page(data)

    def iter_user_followers(
        self,
        user_or_sec_uid: str,
        *,
        amount: int = 0,
        page_size: int = 30,
        max_pages: int | None = None,
    ) -> Iterator[User]:
        """Auto-paginating iterator over a user's followers."""
        sec_uid = self._resolve_sec_uid(user_or_sec_uid)
        return paginate_dual_cursor(
            lambda mn, mx: self.user_followers(
                sec_uid, count=page_size, min_cursor=mn, max_cursor=mx
            ),
            amount=amount,
            max_pages=max_pages,
            key=_item_key,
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
        data = exec_spec(
            self.http,
            ep_users.build_user_list(
                resolved, scene=21, count=count, min_cursor=min_cursor, max_cursor=max_cursor
            ),
        )
        return ep_users.parse_user_list_page(data)

    def iter_user_following(
        self,
        user_or_sec_uid: str,
        *,
        amount: int = 0,
        page_size: int = 30,
        max_pages: int | None = None,
    ) -> Iterator[User]:
        """Auto-paginating iterator over accounts a user follows."""
        sec_uid = self._resolve_sec_uid(user_or_sec_uid)
        return paginate_dual_cursor(
            lambda mn, mx: self.user_following(
                sec_uid, count=page_size, min_cursor=mn, max_cursor=mx
            ),
            amount=amount,
            max_pages=max_pages,
            key=_item_key,
        )

    def notifications(
        self,
        *,
        group_list: str = '[{"count":20,"is_mark_read":0,"group":599,"max_time":0,"min_time":0}]',
    ) -> dict[str, Any]:
        """Fetch logged-in account notifications via /api/notice/multi/."""
        return exec_spec(self.http, ep_users.build_notifications(group_list=group_list))

    def notification_counts(self, *, source: int = 1) -> dict[str, Any]:
        """Fetch unread notification counts per group via `/api/notice/count/` (live-verified)."""
        return exec_spec(self.http, ep_users.build_notification_counts(source=source))

    def account_settings(self) -> dict[str, Any]:
        """Fetch logged-in account settings via /api/user/settings/."""
        return exec_spec(self.http, ep_users.build_account_settings())
