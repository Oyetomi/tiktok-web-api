"""Synchronous and asynchronous user, profile, playlist, and notification services."""
from __future__ import annotations

import time
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from typing import Any

from .. import config, exceptions
from ..async_http import AsyncHttpClient
from ..cache import TTLCache
from ..endpoints import discovery as ep_discovery
from ..endpoints import hydration as ep_hydration
from ..endpoints import users as ep_users
from ..http import HttpClient
from ..pagination import async_paginate, async_paginate_dual_cursor, paginate, paginate_dual_cursor
from ..settings import DeviceProfile
from ..types import Collection, Playlist, User, Video
from ..utils import extract_video_id
from ._common import async_exec_spec, exec_spec, id_key, resolve_app_language, resolve_ua

POSTS_BACKUP_S = 300.0  # how long to skip the usual post list after TikTok refused it


class UserService:
    """User profiles, posts, followers/following, stories, notifications, and account info."""

    def __init__(
        self,
        http: HttpClient,
        *,
        cache: TTLCache[str, str] | None = None,
        get_device: Callable[[], DeviceProfile | None] | None = None,
        get_ua: Callable[[], str | None] | None = None,
        resolve_video_id: Callable[[str], str] | None = None,
    ):
        self.http = http
        self._get_device = get_device
        self._get_ua = get_ua
        self._resolve_video_id = resolve_video_id
        self.sec_uid_cache: TTLCache[str, str] = (
            cache if cache is not None else TTLCache(maxsize=512, ttl=3600.0)
        )
        self.uid_cache: TTLCache[str, str] = TTLCache(maxsize=512, ttl=3600.0)
        self._posts_backup_until = 0.0

    def resolve_sec_uid(self, user_or_sec_uid: str) -> str:
        s = user_or_sec_uid.strip().lstrip("@")
        if not s:
            raise ValueError("provide a username or sec_uid")
        if s.startswith("MS4wLj"):
            return s
        key = s.lower()
        cached = self.sec_uid_cache.get(key)
        if cached is not None:
            return cached
        user = self.detail(unique_id=s)
        self.sec_uid_cache.set(key, user.sec_uid)
        if user.id and user.sec_uid:
            self.uid_cache.set(user.sec_uid, user.id)
        return user.sec_uid

    def resolve_numeric_user_id(self, user_or_sec_uid: str) -> str:
        s = user_or_sec_uid.strip().lstrip("@")
        if not s:
            raise ValueError("provide a username, user_id, or sec_uid")
        if s.isdigit():
            return s
        cached = self.uid_cache.get(s)
        if cached:
            return cached
        if s.startswith("MS4wLj"):
            try:
                u = self.detail(sec_uid=s)
                if u.id:
                    self.uid_cache.set(s, u.id)
                    return u.id
            except Exception:
                pass
            me_data = self.account_info().get("data") or {}
            if me_data.get("sec_user_id") == s and me_data.get("user_id_str"):
                uid = str(me_data["user_id_str"])
                self.uid_cache.set(s, uid)
                return uid
            raise exceptions.NotFound(
                "Could not resolve numeric user_id from sec_uid; pass @username or numeric user_id"
            )
        user = self.detail(unique_id=s)
        if user.sec_uid:
            self.sec_uid_cache.set(s.lower(), user.sec_uid)
            self.uid_cache.set(user.sec_uid, user.id)
        return user.id

    def account_info(self) -> dict[str, Any]:
        return exec_spec(self.http, ep_users.build_account_info())

    def account_settings(self) -> dict[str, Any]:
        return exec_spec(self.http, ep_users.build_account_settings())

    def notifications(
        self,
        *,
        group_list: str = ep_users.ACTIVITY_NOTICES,
    ) -> dict[str, Any]:
        return exec_spec(self.http, ep_users.build_notifications(group_list=group_list))

    def notification_counts(self, *, source: int = 1) -> dict[str, Any]:
        return exec_spec(self.http, ep_users.build_notification_counts(source=source))

    def detail(self, *, unique_id: str | None = None, sec_uid: str | None = None) -> User:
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
                    headers={"User-Agent": resolve_ua(self.http, self._get_ua), "Accept": "text/html"},
                    timeout=config.DEFAULT_TIMEOUT,
                )
                return ep_hydration.parse_user_detail_html(r.text, unique_id=unique_id)
            except (exceptions.NotFound, exceptions.PrivateAccount):
                raise
            except Exception:
                raise api_err from None

    def me(self) -> User:
        data = self.account_info().get("data") or {}
        sec_uid = data.get("sec_user_id")
        username = data.get("username")
        if not sec_uid and not username:
            raise exceptions.AuthError("Not logged in — account_info returned no user")
        return self.detail(unique_id=username, sec_uid=sec_uid)

    def user_id_from_username(self, username: str) -> str:
        return self.detail(unique_id=username.strip().lstrip("@")).id

    def stories(
        self, user_id_or_username: str, *, count: int = 10, cursor: int = 0
    ) -> dict[str, Any]:
        s = user_id_or_username.strip().lstrip("@")
        author_id = s if s.isdigit() else self.user_id_from_username(s)
        return exec_spec(
            self.http, ep_users.build_user_stories(author_id, count=count, cursor=cursor)
        )

    def _creator_posts_fallback(
        self, resolved_sec_uid: str, *, count: int, cursor: int
    ) -> tuple[list[Video], int, bool]:
        lang = resolve_app_language(self.http, self._get_device)
        fb_data = exec_spec(
            self.http,
            ep_users.build_user_posts_creator_fallback(
                resolved_sec_uid, count=count, cursor=cursor, app_language=lang
            ),
        )
        return ep_users.parse_creator_fallback_page(fb_data)

    def posts(
        self, sec_uid: str, *, count: int = 16, cursor: int = 0
    ) -> tuple[list[Video], int, bool]:
        resolved = self.resolve_sec_uid(sec_uid)
        lang = resolve_app_language(self.http, self._get_device)
        if time.monotonic() >= self._posts_backup_until:
            try:
                data = exec_spec(
                    self.http,
                    ep_users.build_user_posts(resolved, count=count, cursor=cursor, app_language=lang),
                )
                return ep_users.parse_video_list_page(data)
            except (exceptions.SignatureError, exceptions.RateLimited):
                pass
        self._posts_backup_until = 0.0  # if the backup fails too, start over with the usual list
        page = self._creator_posts_fallback(resolved, count=count, cursor=cursor)
        self._posts_backup_until = time.monotonic() + POSTS_BACKUP_S
        return page

    def iter_posts(
        self,
        user_or_sec_uid: str,
        *,
        amount: int = 0,
        page_size: int = 30,
        max_pages: int | None = None,
    ) -> Iterator[Video]:
        sec_uid = self.resolve_sec_uid(user_or_sec_uid)
        return paginate(
            lambda cur: self.posts(sec_uid, count=page_size, cursor=cur),
            amount=amount,
            max_pages=max_pages,
            key=id_key,
        )

    def reposts(
        self, sec_uid: str, *, count: int = 30, cursor: int = 0
    ) -> tuple[list[Video], int, bool]:
        raw_arg = sec_uid.strip().lstrip("@")
        if raw_arg.isdigit():
            return self.upvotes(raw_arg, offset=cursor, count=count)
        resolved = self.resolve_sec_uid(sec_uid)
        try:
            data = exec_spec(
                self.http, ep_users.build_user_reposts(resolved, count=count, cursor=cursor)
            )
            return ep_users.parse_video_list_page(data)
        except (exceptions.SignatureError, exceptions.RateLimited):
            uid = self.resolve_numeric_user_id(resolved if resolved == raw_arg else raw_arg)
            return self.upvotes(uid, offset=cursor, count=count)

    def upvotes(
        self,
        user_id_or_username: str,
        *,
        offset: int = 0,
        count: int = 30,
        scene: int = 0,
    ) -> tuple[list[Video], int, bool]:
        uid = self.resolve_numeric_user_id(user_id_or_username)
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
        s = str(aweme_id).strip()
        if s.isdigit():
            video_id = s
        elif self._resolve_video_id is not None:
            video_id = self._resolve_video_id(s)
        else:
            video_id = extract_video_id(s)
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
        return paginate(
            lambda cur: self.video_reposters(aweme_id, cursor=cur, count=page_size),
            amount=amount,
            max_pages=max_pages,
            key=id_key,
        )

    def iter_reposts(
        self,
        user_or_sec_uid: str,
        *,
        amount: int = 0,
        page_size: int = 30,
        max_pages: int | None = None,
    ) -> Iterator[Video]:
        raw = user_or_sec_uid.strip().lstrip("@")
        target = raw if raw.isdigit() else self.resolve_sec_uid(user_or_sec_uid)
        return paginate(
            lambda cur: self.reposts(target, count=page_size, cursor=cur),
            amount=amount,
            max_pages=max_pages,
            key=id_key,
        )

    def liked(
        self, sec_uid: str, *, count: int = 30, cursor: int = 0
    ) -> tuple[list[Video], int, bool]:
        resolved = self.resolve_sec_uid(sec_uid)
        data = exec_spec(self.http, ep_users.build_user_liked(resolved, count=count, cursor=cursor))
        return ep_users.parse_video_list_page(data)

    def iter_liked(
        self,
        user_or_sec_uid: str,
        *,
        amount: int = 0,
        page_size: int = 30,
        max_pages: int | None = None,
    ) -> Iterator[Video]:
        sec_uid = self.resolve_sec_uid(user_or_sec_uid)
        return paginate(
            lambda cur: self.liked(sec_uid, count=page_size, cursor=cur),
            amount=amount,
            max_pages=max_pages,
            key=id_key,
        )

    def saved(
        self, sec_uid: str | None = None, *, count: int = 30, cursor: int = 0
    ) -> tuple[list[Video], int, bool]:
        if sec_uid:
            resolved = self.resolve_sec_uid(sec_uid)
        else:
            me_data = self.account_info().get("data") or {}
            resolved = str(me_data.get("sec_user_id") or "")
            if not resolved:
                raise exceptions.AuthError("Provide sec_uid or log in first")
        data = exec_spec(self.http, ep_users.build_user_saved(resolved, count=count, cursor=cursor))
        return ep_users.parse_video_list_page(data)

    def iter_saved(
        self,
        sec_uid: str | None = None,
        *,
        amount: int = 0,
        page_size: int = 30,
        max_pages: int | None = None,
    ) -> Iterator[Video]:
        if sec_uid:
            resolved = self.resolve_sec_uid(sec_uid)
        else:
            me_data = self.account_info().get("data") or {}
            resolved = str(me_data.get("sec_user_id") or "")
            if not resolved:
                raise exceptions.AuthError("Provide sec_uid or log in first")
        return paginate(
            lambda cur: self.saved(resolved, count=page_size, cursor=cur),
            amount=amount,
            max_pages=max_pages,
            key=id_key,
        )

    def _own_id(self, field: str) -> str:
        data = self.account_info().get("data") or {}
        value = str(data.get(field) or "")
        if not value:
            raise exceptions.AuthError("Not logged in")
        return value

    def blocked(self, *, count: int = 20, offset: int = 0) -> tuple[list[User], int, bool]:
        data = exec_spec(self.http, ep_users.build_blocked_users(count=count, offset=offset))
        return ep_users.parse_blocked_users_page(data)

    def iter_blocked(
        self, *, amount: int = 0, page_size: int = 20, max_pages: int | None = None
    ) -> Iterator[User]:
        return paginate(
            lambda cur: self.blocked(count=page_size, offset=cur),
            amount=amount,
            max_pages=max_pages,
            key=id_key,
        )

    def follow_requests(self, *, count: int = 20, max_time: int = 0) -> tuple[list[User], int, bool]:
        user_id = self._own_id("user_id_str")
        spec = ep_users.build_follow_requests(user_id, count=count, max_time=max_time)
        return ep_users.parse_follow_requests_page(exec_spec(self.http, spec))

    def iter_follow_requests(
        self, *, amount: int = 0, page_size: int = 20, max_pages: int | None = None
    ) -> Iterator[User]:
        return paginate(
            lambda cur: self.follow_requests(count=page_size, max_time=cur),
            amount=amount,
            max_pages=max_pages,
            key=id_key,
        )

    def collections(
        self, sec_uid: str | None = None, *, count: int = 30, cursor: int = 0
    ) -> tuple[list[Collection], int, bool]:
        """Your own collections, private ones included, or another user's public ones."""
        resolved = self.resolve_sec_uid(sec_uid) if sec_uid else self._own_id("sec_user_id")
        spec = ep_users.build_user_collections(
            resolved, count=count, cursor=cursor, public_only=bool(sec_uid)
        )
        return ep_users.parse_user_collections_page(exec_spec(self.http, spec))

    def iter_collections(
        self,
        sec_uid: str | None = None,
        *,
        amount: int = 0,
        page_size: int = 30,
        max_pages: int | None = None,
    ) -> Iterator[Collection]:
        return paginate(
            lambda cur: self.collections(sec_uid, count=page_size, cursor=cur),
            amount=amount,
            max_pages=max_pages,
            key=id_key,
        )

    def collection_videos(
        self, collection_id: str, *, count: int = 30, cursor: int = 0
    ) -> tuple[list[Video], int, bool]:
        spec = ep_users.build_collection_videos(collection_id, count=count, cursor=cursor)
        return ep_users.parse_video_list_page(exec_spec(self.http, spec))

    def iter_collection_videos(
        self,
        collection_id: str,
        *,
        amount: int = 0,
        page_size: int = 30,
        max_pages: int | None = None,
    ) -> Iterator[Video]:
        return paginate(
            lambda cur: self.collection_videos(collection_id, count=page_size, cursor=cur),
            amount=amount,
            max_pages=max_pages,
            key=id_key,
        )

    def playlists(self, sec_uid: str, *, count: int = 20, cursor: int = 0) -> dict[str, Any]:
        resolved = self.resolve_sec_uid(sec_uid)
        return exec_spec(
            self.http, ep_users.build_user_playlists(resolved, count=count, cursor=cursor)
        )

    def playlists_typed(
        self, sec_uid: str, *, count: int = 20, cursor: int = 0
    ) -> tuple[list[Playlist], int, bool]:
        data = self.playlists(sec_uid, count=count, cursor=cursor)
        return ep_users.parse_user_playlists_page(data)

    def iter_playlists(
        self,
        user_or_sec_uid: str,
        *,
        amount: int = 0,
        page_size: int = 20,
        max_pages: int | None = None,
    ) -> Iterator[Playlist]:
        sec_uid = self.resolve_sec_uid(user_or_sec_uid)
        return paginate(
            lambda cur: self.playlists_typed(sec_uid, count=page_size, cursor=cur),
            amount=amount,
            max_pages=max_pages,
            key=id_key,
        )

    def playlist_videos(
        self, mix_id: str, *, count: int = 30, cursor: int = 0
    ) -> tuple[list[Video], int, bool]:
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
        return paginate(
            lambda cur: self.playlist_videos(mix_id, count=page_size, cursor=cur),
            amount=amount,
            max_pages=max_pages,
            key=id_key,
        )

    def followers(
        self, sec_uid: str, *, count: int = 30, min_cursor: int = 0, max_cursor: int = 0
    ) -> tuple[list[User], int, int, bool]:
        resolved = self.resolve_sec_uid(sec_uid)
        data = exec_spec(
            self.http,
            ep_users.build_user_list(
                resolved, scene=67, count=count, min_cursor=min_cursor, max_cursor=max_cursor
            ),
        )
        return ep_users.parse_user_list_page(data)

    def iter_followers(
        self,
        user_or_sec_uid: str,
        *,
        amount: int = 0,
        page_size: int = 30,
        max_pages: int | None = None,
    ) -> Iterator[User]:
        sec_uid = self.resolve_sec_uid(user_or_sec_uid)
        return paginate_dual_cursor(
            lambda mn, mx: self.followers(sec_uid, count=page_size, min_cursor=mn, max_cursor=mx),
            amount=amount,
            max_pages=max_pages,
            key=id_key,
        )

    def following(
        self, sec_uid: str, *, count: int = 30, min_cursor: int = 0, max_cursor: int = 0
    ) -> tuple[list[User], int, int, bool]:
        resolved = self.resolve_sec_uid(sec_uid)
        data = exec_spec(
            self.http,
            ep_users.build_user_list(
                resolved, scene=21, count=count, min_cursor=min_cursor, max_cursor=max_cursor
            ),
        )
        return ep_users.parse_user_list_page(data)

    def iter_following(
        self,
        user_or_sec_uid: str,
        *,
        amount: int = 0,
        page_size: int = 30,
        max_pages: int | None = None,
    ) -> Iterator[User]:
        sec_uid = self.resolve_sec_uid(user_or_sec_uid)
        return paginate_dual_cursor(
            lambda mn, mx: self.following(sec_uid, count=page_size, min_cursor=mn, max_cursor=mx),
            amount=amount,
            max_pages=max_pages,
            key=id_key,
        )


class AsyncUserService:
    """Native async user profiles, posts, followers/following, stories, and account info."""

    def __init__(
        self,
        http: AsyncHttpClient,
        *,
        cache: TTLCache[str, str] | None = None,
        get_device: Callable[[], DeviceProfile | None] | None = None,
        get_ua: Callable[[], str | None] | None = None,
        resolve_video_id: Callable[[str], Awaitable[str]] | None = None,
    ):
        self.http = http
        self._get_device = get_device
        self._get_ua = get_ua
        self._resolve_video_id = resolve_video_id
        self.sec_uid_cache: TTLCache[str, str] = (
            cache if cache is not None else TTLCache(maxsize=512, ttl=3600.0)
        )
        self.uid_cache: TTLCache[str, str] = TTLCache(maxsize=512, ttl=3600.0)
        self._posts_backup_until = 0.0

    async def resolve_sec_uid(self, user_or_sec_uid: str) -> str:
        s = user_or_sec_uid.strip().lstrip("@")
        if not s:
            raise ValueError("provide a username or sec_uid")
        if s.startswith("MS4wLj"):
            return s
        key = s.lower()
        cached = self.sec_uid_cache.get(key)
        if cached is not None:
            return cached
        user = await self.detail(unique_id=s)
        self.sec_uid_cache.set(key, user.sec_uid)
        if user.id and user.sec_uid:
            self.uid_cache.set(user.sec_uid, user.id)
        return user.sec_uid

    async def resolve_numeric_user_id(self, user_or_sec_uid: str) -> str:
        s = user_or_sec_uid.strip().lstrip("@")
        if not s:
            raise ValueError("provide a username, user_id, or sec_uid")
        if s.isdigit():
            return s
        cached = self.uid_cache.get(s)
        if cached:
            return cached
        if s.startswith("MS4wLj"):
            try:
                u = await self.detail(sec_uid=s)
                if u.id:
                    self.uid_cache.set(s, u.id)
                    return u.id
            except Exception:
                pass
            me_data = (await self.account_info()).get("data") or {}
            if me_data.get("sec_user_id") == s and me_data.get("user_id_str"):
                uid = str(me_data["user_id_str"])
                self.uid_cache.set(s, uid)
                return uid
            raise exceptions.NotFound(
                "Could not resolve numeric user_id from sec_uid; pass @username or numeric user_id"
            )
        user = await self.detail(unique_id=s)
        if user.sec_uid:
            self.sec_uid_cache.set(s.lower(), user.sec_uid)
            self.uid_cache.set(user.sec_uid, user.id)
        return user.id

    async def account_info(self) -> dict[str, Any]:
        return await async_exec_spec(self.http, ep_users.build_account_info())

    async def account_settings(self) -> dict[str, Any]:
        return await async_exec_spec(self.http, ep_users.build_account_settings())

    async def notifications(
        self,
        *,
        group_list: str = ep_users.ACTIVITY_NOTICES,
    ) -> dict[str, Any]:
        return await async_exec_spec(
            self.http, ep_users.build_notifications(group_list=group_list)
        )

    async def notification_counts(self, *, source: int = 1) -> dict[str, Any]:
        return await async_exec_spec(self.http, ep_users.build_notification_counts(source=source))

    async def detail(
        self, *, unique_id: str | None = None, sec_uid: str | None = None
    ) -> User:
        try:
            data = await async_exec_spec(
                self.http, ep_users.build_user_detail(unique_id=unique_id, sec_uid=sec_uid)
            )
            return ep_users.parse_user_detail(data)
        except (exceptions.InvalidResponse, exceptions.SignatureError, exceptions.RateLimited) as api_err:
            if not unique_id or not hasattr(self.http, "raw_request"):
                raise
            try:
                r = await self.http.raw_request(
                    "GET",
                    ep_hydration.user_profile_html_url(unique_id),
                    headers={"User-Agent": resolve_ua(self.http, self._get_ua), "Accept": "text/html"},
                    timeout=config.DEFAULT_TIMEOUT,
                )
                return ep_hydration.parse_user_detail_html(r.text, unique_id=unique_id)
            except (exceptions.NotFound, exceptions.PrivateAccount):
                raise
            except Exception:
                raise api_err from None

    async def me(self) -> User:
        data = (await self.account_info()).get("data") or {}
        sec_uid = data.get("sec_user_id")
        username = data.get("username")
        if not sec_uid and not username:
            raise exceptions.AuthError("Not logged in — account_info returned no user")
        return await self.detail(unique_id=username, sec_uid=sec_uid)

    async def user_id_from_username(self, username: str) -> str:
        return (await self.detail(unique_id=username.strip().lstrip("@"))).id

    async def stories(
        self, user_id_or_username: str, *, count: int = 10, cursor: int = 0
    ) -> dict[str, Any]:
        s = user_id_or_username.strip().lstrip("@")
        author_id = s if s.isdigit() else await self.user_id_from_username(s)
        return await async_exec_spec(
            self.http, ep_users.build_user_stories(author_id, count=count, cursor=cursor)
        )

    async def posts(
        self, sec_uid: str, *, count: int = 16, cursor: int = 0
    ) -> tuple[list[Video], int, bool]:
        resolved = await self.resolve_sec_uid(sec_uid)
        lang = resolve_app_language(self.http, self._get_device)
        if time.monotonic() >= self._posts_backup_until:
            try:
                data = await async_exec_spec(
                    self.http,
                    ep_users.build_user_posts(resolved, count=count, cursor=cursor, app_language=lang),
                )
                return ep_users.parse_video_list_page(data)
            except (exceptions.SignatureError, exceptions.RateLimited):
                pass
        self._posts_backup_until = 0.0  # if the backup fails too, start over with the usual list
        fb_data = await async_exec_spec(
            self.http,
            ep_users.build_user_posts_creator_fallback(
                resolved, count=count, cursor=cursor, app_language=lang
            ),
        )
        page = ep_users.parse_creator_fallback_page(fb_data)
        self._posts_backup_until = time.monotonic() + POSTS_BACKUP_S
        return page

    async def iter_posts(
        self,
        user_or_sec_uid: str,
        *,
        amount: int = 0,
        page_size: int = 30,
        max_pages: int | None = None,
    ) -> AsyncIterator[Video]:
        sec_uid = await self.resolve_sec_uid(user_or_sec_uid)
        async for v in async_paginate(
            lambda cur: self.posts(sec_uid, count=page_size, cursor=cur),
            amount=amount,
            max_pages=max_pages,
            key=id_key,
        ):
            yield v

    async def reposts(
        self, sec_uid: str, *, count: int = 30, cursor: int = 0
    ) -> tuple[list[Video], int, bool]:
        raw_arg = sec_uid.strip().lstrip("@")
        if raw_arg.isdigit():
            return await self.upvotes(raw_arg, offset=cursor, count=count)
        resolved = await self.resolve_sec_uid(sec_uid)
        try:
            data = await async_exec_spec(
                self.http, ep_users.build_user_reposts(resolved, count=count, cursor=cursor)
            )
            return ep_users.parse_video_list_page(data)
        except (exceptions.SignatureError, exceptions.RateLimited):
            uid = await self.resolve_numeric_user_id(
                resolved if resolved == raw_arg else raw_arg
            )
            return await self.upvotes(uid, offset=cursor, count=count)

    async def upvotes(
        self,
        user_id_or_username: str,
        *,
        offset: int = 0,
        count: int = 30,
        scene: int = 0,
    ) -> tuple[list[Video], int, bool]:
        uid = await self.resolve_numeric_user_id(user_id_or_username)
        data = await async_exec_spec(
            self.http,
            ep_users.build_user_reposts_upvote_fallback(
                uid, count=count, offset=offset, scene=scene
            ),
        )
        return ep_users.parse_upvote_item_list_page(data, current_offset=offset)

    async def video_reposters(
        self,
        aweme_id: str,
        *,
        cursor: int = 0,
        count: int = 20,
        scene: int = 0,
    ) -> tuple[list[User], int, bool]:
        s = str(aweme_id).strip()
        if s.isdigit():
            video_id = s
        elif self._resolve_video_id is not None:
            video_id = await self._resolve_video_id(s)
        else:
            video_id = extract_video_id(s)
        data = await async_exec_spec(
            self.http,
            ep_users.build_video_reposters(video_id, cursor=cursor, count=count, scene=scene),
        )
        return ep_users.parse_video_reposters_page(data)

    async def iter_video_reposters(
        self,
        aweme_id: str,
        *,
        amount: int = 0,
        page_size: int = 20,
        max_pages: int | None = None,
    ) -> AsyncIterator[User]:
        async for u in async_paginate(
            lambda cur: self.video_reposters(aweme_id, cursor=cur, count=page_size),
            amount=amount,
            max_pages=max_pages,
            key=id_key,
        ):
            yield u

    async def iter_reposts(
        self,
        user_or_sec_uid: str,
        *,
        amount: int = 0,
        page_size: int = 30,
        max_pages: int | None = None,
    ) -> AsyncIterator[Video]:
        raw = user_or_sec_uid.strip().lstrip("@")
        target = raw if raw.isdigit() else await self.resolve_sec_uid(user_or_sec_uid)
        async for v in async_paginate(
            lambda cur: self.reposts(target, count=page_size, cursor=cur),
            amount=amount,
            max_pages=max_pages,
            key=id_key,
        ):
            yield v

    async def liked(
        self, sec_uid: str, *, count: int = 30, cursor: int = 0
    ) -> tuple[list[Video], int, bool]:
        resolved = await self.resolve_sec_uid(sec_uid)
        data = await async_exec_spec(
            self.http, ep_users.build_user_liked(resolved, count=count, cursor=cursor)
        )
        return ep_users.parse_video_list_page(data)

    async def iter_liked(
        self,
        user_or_sec_uid: str,
        *,
        amount: int = 0,
        page_size: int = 30,
        max_pages: int | None = None,
    ) -> AsyncIterator[Video]:
        sec_uid = await self.resolve_sec_uid(user_or_sec_uid)
        async for v in async_paginate(
            lambda cur: self.liked(sec_uid, count=page_size, cursor=cur),
            amount=amount,
            max_pages=max_pages,
            key=id_key,
        ):
            yield v

    async def saved(
        self, sec_uid: str | None = None, *, count: int = 30, cursor: int = 0
    ) -> tuple[list[Video], int, bool]:
        if sec_uid:
            resolved = await self.resolve_sec_uid(sec_uid)
        else:
            me_data = (await self.account_info()).get("data") or {}
            resolved = str(me_data.get("sec_user_id") or "")
            if not resolved:
                raise exceptions.AuthError("Provide sec_uid or log in first")
        data = await async_exec_spec(
            self.http, ep_users.build_user_saved(resolved, count=count, cursor=cursor)
        )
        return ep_users.parse_video_list_page(data)

    async def iter_saved(
        self,
        sec_uid: str | None = None,
        *,
        amount: int = 0,
        page_size: int = 30,
        max_pages: int | None = None,
    ) -> AsyncIterator[Video]:
        if sec_uid:
            resolved = await self.resolve_sec_uid(sec_uid)
        else:
            me_data = (await self.account_info()).get("data") or {}
            resolved = str(me_data.get("sec_user_id") or "")
            if not resolved:
                raise exceptions.AuthError("Provide sec_uid or log in first")
        async for v in async_paginate(
            lambda cur: self.saved(resolved, count=page_size, cursor=cur),
            amount=amount,
            max_pages=max_pages,
            key=id_key,
        ):
            yield v

    async def _own_id(self, field: str) -> str:
        data = (await self.account_info()).get("data") or {}
        value = str(data.get(field) or "")
        if not value:
            raise exceptions.AuthError("Not logged in")
        return value

    async def blocked(self, *, count: int = 20, offset: int = 0) -> tuple[list[User], int, bool]:
        data = await async_exec_spec(self.http, ep_users.build_blocked_users(count=count, offset=offset))
        return ep_users.parse_blocked_users_page(data)

    def iter_blocked(
        self, *, amount: int = 0, page_size: int = 20, max_pages: int | None = None
    ) -> AsyncIterator[User]:
        return async_paginate(
            lambda cur: self.blocked(count=page_size, offset=cur),
            amount=amount,
            max_pages=max_pages,
            key=id_key,
        )

    async def follow_requests(self, *, count: int = 20, max_time: int = 0) -> tuple[list[User], int, bool]:
        user_id = await self._own_id("user_id_str")
        spec = ep_users.build_follow_requests(user_id, count=count, max_time=max_time)
        return ep_users.parse_follow_requests_page(await async_exec_spec(self.http, spec))

    def iter_follow_requests(
        self, *, amount: int = 0, page_size: int = 20, max_pages: int | None = None
    ) -> AsyncIterator[User]:
        return async_paginate(
            lambda cur: self.follow_requests(count=page_size, max_time=cur),
            amount=amount,
            max_pages=max_pages,
            key=id_key,
        )

    async def collections(
        self, sec_uid: str | None = None, *, count: int = 30, cursor: int = 0
    ) -> tuple[list[Collection], int, bool]:
        """Your own collections, private ones included, or another user's public ones."""
        if sec_uid:
            resolved = await self.resolve_sec_uid(sec_uid)
        else:
            resolved = await self._own_id("sec_user_id")
        spec = ep_users.build_user_collections(
            resolved, count=count, cursor=cursor, public_only=bool(sec_uid)
        )
        return ep_users.parse_user_collections_page(await async_exec_spec(self.http, spec))

    def iter_collections(
        self,
        sec_uid: str | None = None,
        *,
        amount: int = 0,
        page_size: int = 30,
        max_pages: int | None = None,
    ) -> AsyncIterator[Collection]:
        return async_paginate(
            lambda cur: self.collections(sec_uid, count=page_size, cursor=cur),
            amount=amount,
            max_pages=max_pages,
            key=id_key,
        )

    async def collection_videos(
        self, collection_id: str, *, count: int = 30, cursor: int = 0
    ) -> tuple[list[Video], int, bool]:
        spec = ep_users.build_collection_videos(collection_id, count=count, cursor=cursor)
        return ep_users.parse_video_list_page(await async_exec_spec(self.http, spec))

    def iter_collection_videos(
        self,
        collection_id: str,
        *,
        amount: int = 0,
        page_size: int = 30,
        max_pages: int | None = None,
    ) -> AsyncIterator[Video]:
        return async_paginate(
            lambda cur: self.collection_videos(collection_id, count=page_size, cursor=cur),
            amount=amount,
            max_pages=max_pages,
            key=id_key,
        )

    async def playlists(
        self, sec_uid: str, *, count: int = 20, cursor: int = 0
    ) -> dict[str, Any]:
        resolved = await self.resolve_sec_uid(sec_uid)
        return await async_exec_spec(
            self.http, ep_users.build_user_playlists(resolved, count=count, cursor=cursor)
        )

    async def playlists_typed(
        self, sec_uid: str, *, count: int = 20, cursor: int = 0
    ) -> tuple[list[Playlist], int, bool]:
        data = await self.playlists(sec_uid, count=count, cursor=cursor)
        return ep_users.parse_user_playlists_page(data)

    async def iter_playlists(
        self,
        user_or_sec_uid: str,
        *,
        amount: int = 0,
        page_size: int = 20,
        max_pages: int | None = None,
    ) -> AsyncIterator[Playlist]:
        sec_uid = await self.resolve_sec_uid(user_or_sec_uid)
        async for pl in async_paginate(
            lambda cur: self.playlists_typed(sec_uid, count=page_size, cursor=cur),
            amount=amount,
            max_pages=max_pages,
            key=id_key,
        ):
            yield pl

    async def playlist_videos(
        self, mix_id: str, *, count: int = 30, cursor: int = 0
    ) -> tuple[list[Video], int, bool]:
        data = await async_exec_spec(
            self.http, ep_discovery.build_playlist_videos(mix_id, count=count, cursor=cursor)
        )
        return ep_users.parse_video_list_page(data)

    async def iter_playlist_videos(
        self,
        mix_id: str,
        *,
        amount: int = 0,
        page_size: int = 30,
        max_pages: int | None = None,
    ) -> AsyncIterator[Video]:
        async for v in async_paginate(
            lambda cur: self.playlist_videos(mix_id, count=page_size, cursor=cur),
            amount=amount,
            max_pages=max_pages,
            key=id_key,
        ):
            yield v

    async def followers(
        self, sec_uid: str, *, count: int = 30, min_cursor: int = 0, max_cursor: int = 0
    ) -> tuple[list[User], int, int, bool]:
        resolved = await self.resolve_sec_uid(sec_uid)
        data = await async_exec_spec(
            self.http,
            ep_users.build_user_list(
                resolved, scene=67, count=count, min_cursor=min_cursor, max_cursor=max_cursor
            ),
        )
        return ep_users.parse_user_list_page(data)

    async def iter_followers(
        self,
        user_or_sec_uid: str,
        *,
        amount: int = 0,
        page_size: int = 30,
        max_pages: int | None = None,
    ) -> AsyncIterator[User]:
        sec_uid = await self.resolve_sec_uid(user_or_sec_uid)
        async for u in async_paginate_dual_cursor(
            lambda mn, mx: self.followers(sec_uid, count=page_size, min_cursor=mn, max_cursor=mx),
            amount=amount,
            max_pages=max_pages,
            key=id_key,
        ):
            yield u

    async def following(
        self, sec_uid: str, *, count: int = 30, min_cursor: int = 0, max_cursor: int = 0
    ) -> tuple[list[User], int, int, bool]:
        resolved = await self.resolve_sec_uid(sec_uid)
        data = await async_exec_spec(
            self.http,
            ep_users.build_user_list(
                resolved, scene=21, count=count, min_cursor=min_cursor, max_cursor=max_cursor
            ),
        )
        return ep_users.parse_user_list_page(data)

    async def iter_following(
        self,
        user_or_sec_uid: str,
        *,
        amount: int = 0,
        page_size: int = 30,
        max_pages: int | None = None,
    ) -> AsyncIterator[User]:
        sec_uid = await self.resolve_sec_uid(user_or_sec_uid)
        async for u in async_paginate_dual_cursor(
            lambda mn, mx: self.following(sec_uid, count=page_size, min_cursor=mn, max_cursor=mx),
            amount=amount,
            max_pages=max_pages,
            key=id_key,
        ):
            yield u
