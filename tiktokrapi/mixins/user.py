"""User-related Client mixin delegating to `ServiceRegistry.users`."""
from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from ..cache import TTLCache
from ..endpoints import users as ep_users
from ..pagination import paginate, paginate_dual_cursor
from ..services._common import id_key
from ..types import Collection, Playlist, User, Video
from ._base import _ClientMixinBase


class UserMixin(_ClientMixinBase):
    def _get_sec_uid_cache(self) -> TTLCache[str, str]:
        svc = getattr(self, "services", None)
        if svc is not None:
            return svc.users.sec_uid_cache
        cache: TTLCache[str, str] | None = getattr(self, "_sec_uid_cache", None)
        if not isinstance(cache, TTLCache):
            cache = TTLCache(maxsize=512, ttl=3600.0)
            self._sec_uid_cache = cache
        return cache

    def _get_uid_cache(self) -> TTLCache[str, str]:
        svc = getattr(self, "services", None)
        if svc is not None:
            return svc.users.uid_cache
        cache: TTLCache[str, str] | None = getattr(self, "_uid_cache", None)
        if not isinstance(cache, TTLCache):
            cache = TTLCache(maxsize=512, ttl=3600.0)
            self._uid_cache = cache
        return cache

    def _resolve_sec_uid(self, user_or_sec_uid: str) -> str:
        """Accept either a TikTok `secUid` (`MS4wLj...`) or a `@username` / handle."""
        if getattr(self, "services", None) is not None and type(self).user_detail is UserMixin.user_detail:
            return self.services.users.resolve_sec_uid(user_or_sec_uid)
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
        return self._services().users.resolve_numeric_user_id(user_or_sec_uid)

    def user_id_from_username(self, username: str) -> str:
        """Resolve numeric `user_id` from a TikTok handle (instagrapi-style helper)."""
        return self._services().users.user_id_from_username(username)

    def user_sec_uid(self, username: str) -> str:
        """Resolve `sec_uid` from a TikTok handle (TTL-cached per Client)."""
        return self._resolve_sec_uid(username)

    def me(self) -> User:
        """Fetch the logged-in account's own typed `User` profile."""
        return self._services().users.me()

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
        return self._services().users.stories(user_id_or_username, count=count, cursor=cursor)

    def user_detail(self, *, unique_id: str | None = None, sec_uid: str | None = None) -> User:
        """Fetch full user profile by username or secUid (with HTML hydration fallback)."""
        return self._services().users.detail(unique_id=unique_id, sec_uid=sec_uid)

    def _user_posts_creator_fallback(
        self,
        resolved_sec_uid: str,
        *,
        count: int,
        cursor: int,
    ) -> tuple[list[Video], int, bool]:
        """Fallback post list via `/api/creator/item_list/` (cursor is epoch ms)."""
        return self._services().users._creator_posts_fallback(
            resolved_sec_uid, count=count, cursor=cursor
        )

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
        return self._services().users.posts(sec_uid, count=count, cursor=cursor)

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
            key=id_key,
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
        return self._services().users.reposts(sec_uid, count=count, cursor=cursor)

    def user_upvotes(
        self,
        user_id_or_username: str,
        *,
        offset: int = 0,
        count: int = 30,
        scene: int = 0,
    ) -> tuple[list[Video], int, bool]:
        """List a user's reposted videos directly via `/tiktok/v1/upvote/item/list` (live-verified)."""
        return self._services().users.upvotes(
            user_id_or_username, offset=offset, count=count, scene=scene
        )

    def video_reposters(
        self,
        aweme_id: str,
        *,
        cursor: int = 0,
        count: int = 20,
        scene: int = 0,
    ) -> tuple[list[User], int, bool]:
        """List users who reposted a video via `/tiktok/v1/upvote/list` (live-verified)."""
        return self._services().users.video_reposters(
            aweme_id, cursor=cursor, count=count, scene=scene
        )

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
            key=id_key,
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
            key=id_key,
        )

    def user_liked(
        self,
        sec_uid: str,
        *,
        count: int = 30,
        cursor: int = 0,
    ) -> tuple[list[Video], int, bool]:
        """List a user's liked videos (if public or self). Accepts `sec_uid` or `@username`."""
        return self._services().users.liked(sec_uid, count=count, cursor=cursor)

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
            key=id_key,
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
        return self._services().users.saved(sec_uid, count=count, cursor=cursor)

    def iter_user_saved(
        self,
        sec_uid: str | None = None,
        *,
        amount: int = 0,
        page_size: int = 30,
        max_pages: int | None = None,
    ) -> Iterator[Video]:
        """Auto-paginating iterator over saved/bookmarked videos."""
        if type(self).user_saved is UserMixin.user_saved:
            return self._services().users.iter_saved(
                sec_uid, amount=amount, page_size=page_size, max_pages=max_pages
            )
        target = self._resolve_sec_uid(sec_uid) if sec_uid else None
        return paginate(
            lambda cur: self.user_saved(target, count=page_size, cursor=cur),
            amount=amount,
            max_pages=max_pages,
            key=id_key,
        )

    def blocked_users(self, *, count: int = 20, offset: int = 0) -> tuple[list[User], int, bool]:
        """List the accounts you have blocked."""
        return self._services().users.blocked(count=count, offset=offset)

    def iter_blocked_users(
        self, *, amount: int = 0, page_size: int = 20, max_pages: int | None = None
    ) -> Iterator[User]:
        """Auto-paginating iterator over the accounts you have blocked."""
        return self._services().users.iter_blocked(
            amount=amount, page_size=page_size, max_pages=max_pages
        )

    def follow_requests(self, *, count: int = 20, max_time: int = 0) -> tuple[list[User], int, bool]:
        """List people waiting for you to accept their follow (private accounts)."""
        return self._services().users.follow_requests(count=count, max_time=max_time)

    def iter_follow_requests(
        self, *, amount: int = 0, page_size: int = 20, max_pages: int | None = None
    ) -> Iterator[User]:
        """Auto-paginating iterator over pending follow requests."""
        return self._services().users.iter_follow_requests(
            amount=amount, page_size=page_size, max_pages=max_pages
        )

    def user_collections(
        self, sec_uid: str | None = None, *, count: int = 30, cursor: int = 0
    ) -> tuple[list[Collection], int, bool]:
        """List collections of saved videos: your own (private ones included) when `sec_uid` is
        omitted, or the public ones of another `sec_uid` or `@username`."""
        return self._services().users.collections(sec_uid, count=count, cursor=cursor)

    def iter_user_collections(
        self,
        sec_uid: str | None = None,
        *,
        amount: int = 0,
        page_size: int = 30,
        max_pages: int | None = None,
    ) -> Iterator[Collection]:
        """Auto-paginating iterator over collections of saved videos."""
        return self._services().users.iter_collections(
            sec_uid, amount=amount, page_size=page_size, max_pages=max_pages
        )

    def collection_videos(
        self, collection_id: str, *, count: int = 30, cursor: int = 0
    ) -> tuple[list[Video], int, bool]:
        """List the videos in a collection."""
        return self._services().users.collection_videos(collection_id, count=count, cursor=cursor)

    def iter_collection_videos(
        self,
        collection_id: str,
        *,
        amount: int = 0,
        page_size: int = 30,
        max_pages: int | None = None,
    ) -> Iterator[Video]:
        """Auto-paginating iterator over the videos in a collection."""
        return self._services().users.iter_collection_videos(
            collection_id, amount=amount, page_size=page_size, max_pages=max_pages
        )

    def user_playlists(
        self,
        sec_uid: str,
        *,
        count: int = 20,
        cursor: int = 0,
    ) -> dict[str, Any]:
        """List a user's playlists raw JSON (accepts `sec_uid` or `@username`)."""
        return self._services().users.playlists(sec_uid, count=count, cursor=cursor)

    def user_playlists_typed(
        self,
        sec_uid: str,
        *,
        count: int = 20,
        cursor: int = 0,
    ) -> tuple[list[Playlist], int, bool]:
        """List a user's playlists as typed `Playlist` models."""
        return self._services().users.playlists_typed(sec_uid, count=count, cursor=cursor)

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
            key=id_key,
        )

    def playlist_videos(
        self,
        mix_id: str,
        *,
        count: int = 30,
        cursor: int = 0,
    ) -> tuple[list[Video], int, bool]:
        """List videos inside a playlist via `/api/mix/item_list/`."""
        return self._services().users.playlist_videos(mix_id, count=count, cursor=cursor)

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
            key=id_key,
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
        return self._services().users.followers(
            sec_uid, count=count, min_cursor=min_cursor, max_cursor=max_cursor
        )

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
            key=id_key,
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
        return self._services().users.following(
            sec_uid, count=count, min_cursor=min_cursor, max_cursor=max_cursor
        )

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
            key=id_key,
        )

    def notifications(
        self,
        *,
        group_list: str = ep_users.ACTIVITY_NOTICES,
    ) -> dict[str, Any]:
        """Fetch recent likes, comments, and new followers. This clears their unread counts."""
        return self._services().users.notifications(group_list=group_list)

    def notification_counts(self, *, source: int = 1) -> dict[str, Any]:
        """Fetch unread notification counts per group via `/api/notice/count/` (live-verified)."""
        return self._services().users.notification_counts(source=source)

    def account_settings(self) -> dict[str, Any]:
        """Fetch logged-in account settings via /api/user/settings/."""
        return self._services().users.account_settings()
