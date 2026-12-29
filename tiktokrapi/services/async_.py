"""Composable native asynchronous domain services backed by `AsyncHttpClient` and Sans-I/O `endpoints/`."""
from __future__ import annotations

import asyncio
import builtins
import contextlib
import time
from collections.abc import AsyncIterator, Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from .. import config, exceptions
from ..async_http import AsyncHttpClient
from ..cache import TTLCache
from ..endpoints import comments as ep_comments
from ..endpoints import direct as ep_direct
from ..endpoints import discovery as ep_discovery
from ..endpoints import feeds as ep_feeds
from ..endpoints import hydration as ep_hydration
from ..endpoints import interact as ep_interact
from ..endpoints import live as ep_live
from ..endpoints import users as ep_users
from ..im_proto import (
    CONV_TYPE_ONE_TO_ONE,
    INPUT_SCENE_UNKNOWN,
    REACTION_TYPE_EMOJI,
    SORT_ACTIVE_TIME,
    IMResponse,
    decode_response_envelope,
)
from ..pagination import async_paginate, async_paginate_dual_cursor
from ..types import (
    Comment,
    ExploreCategory,
    HashtagDetail,
    LiveGift,
    LiveRoom,
    Music,
    Playlist,
    SearchSuggestion,
    User,
    Video,
)
from ..utils import extract_video_id
from ..webcast_proto import (
    LiveEvent,
    WebcastFetchResult,
    decode_push_frame,
    decode_push_frame_payload,
    decode_webcast_fetch_result,
    encode_ack_frame,
    encode_heartbeat_frame,
)


def _id_key(item: Any) -> Any:
    return getattr(item, "id", item)


def _cid_key(item: Any) -> Any:
    return getattr(item, "cid", item)


class AsyncUserService:
    """Native async user profiles, posts, followers/following, stories, and account info."""

    def __init__(self, http: AsyncHttpClient, *, cache: TTLCache[str, str] | None = None):
        self.http = http
        self.sec_uid_cache: TTLCache[str, str] = (
            cache if cache is not None else TTLCache(maxsize=512, ttl=3600.0)
        )
        self.uid_cache: TTLCache[str, str] = TTLCache(maxsize=512, ttl=3600.0)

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
        return await self.http.execute(ep_users.build_account_info())

    async def account_settings(self) -> dict[str, Any]:
        return await self.http.execute(ep_users.build_account_settings())

    async def notifications(
        self,
        *,
        group_list: str = '[{"count":20,"is_mark_read":0,"group":599,"max_time":0,"min_time":0}]',
    ) -> dict[str, Any]:
        return await self.http.execute(ep_users.build_notifications(group_list=group_list))

    async def notification_counts(self, *, source: int = 1) -> dict[str, Any]:
        return await self.http.execute(ep_users.build_notification_counts(source=source))

    async def detail(
        self, *, unique_id: str | None = None, sec_uid: str | None = None
    ) -> User:
        try:
            data = await self.http.execute(
                ep_users.build_user_detail(unique_id=unique_id, sec_uid=sec_uid)
            )
            return ep_users.parse_user_detail(data)
        except (exceptions.InvalidResponse, exceptions.SignatureError, exceptions.RateLimited) as api_err:
            if not unique_id:
                raise
            try:
                r = await self.http.raw_request(
                    "GET",
                    ep_hydration.user_profile_html_url(unique_id),
                    headers={"User-Agent": self.http.ua, "Accept": "text/html"},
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
        return await self.http.execute(
            ep_users.build_user_stories(author_id, count=count, cursor=cursor)
        )

    async def posts(
        self, sec_uid: str, *, count: int = 16, cursor: int = 0
    ) -> tuple[list[Video], int, bool]:
        resolved = await self.resolve_sec_uid(sec_uid)
        lang = self.http.device.app_language
        try:
            data = await self.http.execute(
                ep_users.build_user_posts(resolved, count=count, cursor=cursor, app_language=lang)
            )
            return ep_users.parse_video_list_page(data)
        except (exceptions.SignatureError, exceptions.RateLimited):
            fb_data = await self.http.execute(
                ep_users.build_user_posts_creator_fallback(
                    resolved, count=count, cursor=cursor, app_language=lang
                )
            )
            return ep_users.parse_creator_fallback_page(fb_data)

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
            key=_id_key,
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
            data = await self.http.execute(
                ep_users.build_user_reposts(resolved, count=count, cursor=cursor)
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
        data = await self.http.execute(
            ep_users.build_user_reposts_upvote_fallback(
                uid, count=count, offset=offset, scene=scene
            )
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
        video_id = (
            extract_video_id(str(aweme_id))
            if not str(aweme_id).strip().isdigit()
            else str(aweme_id).strip()
        )
        data = await self.http.execute(
            ep_users.build_video_reposters(video_id, cursor=cursor, count=count, scene=scene)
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
            key=_id_key,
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
            key=_id_key,
        ):
            yield v

    async def liked(
        self, sec_uid: str, *, count: int = 30, cursor: int = 0
    ) -> tuple[list[Video], int, bool]:
        resolved = await self.resolve_sec_uid(sec_uid)
        data = await self.http.execute(
            ep_users.build_user_liked(resolved, count=count, cursor=cursor)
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
            key=_id_key,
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
        data = await self.http.execute(
            ep_users.build_user_saved(resolved, count=count, cursor=cursor)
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
            key=_id_key,
        ):
            yield v

    async def playlists(
        self, sec_uid: str, *, count: int = 20, cursor: int = 0
    ) -> dict[str, Any]:
        resolved = await self.resolve_sec_uid(sec_uid)
        return await self.http.execute(
            ep_users.build_user_playlists(resolved, count=count, cursor=cursor)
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
            key=_id_key,
        ):
            yield pl

    async def playlist_videos(
        self, mix_id: str, *, count: int = 30, cursor: int = 0
    ) -> tuple[list[Video], int, bool]:
        data = await self.http.execute(
            ep_discovery.build_playlist_videos(mix_id, count=count, cursor=cursor)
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
            key=_id_key,
        ):
            yield v

    async def followers(
        self, sec_uid: str, *, count: int = 30, min_cursor: int = 0, max_cursor: int = 0
    ) -> tuple[list[User], int, int, bool]:
        resolved = await self.resolve_sec_uid(sec_uid)
        data = await self.http.execute(
            ep_users.build_user_list(
                resolved, scene=67, count=count, min_cursor=min_cursor, max_cursor=max_cursor
            )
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
            key=_id_key,
        ):
            yield u

    async def following(
        self, sec_uid: str, *, count: int = 30, min_cursor: int = 0, max_cursor: int = 0
    ) -> tuple[list[User], int, int, bool]:
        resolved = await self.resolve_sec_uid(sec_uid)
        data = await self.http.execute(
            ep_users.build_user_list(
                resolved, scene=21, count=count, min_cursor=min_cursor, max_cursor=max_cursor
            )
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
            key=_id_key,
        ):
            yield u


class AsyncMusicService:
    """Native async sound metadata, video listings, and streaming MP3 download."""

    def __init__(self, http: AsyncHttpClient):
        self.http = http

    async def detail(self, music_id: str, *, language: str = "en") -> dict[str, Any]:
        return await self.http.execute(
            ep_discovery.build_music_detail(music_id, language=language)
        )

    async def info(self, music_id: str, *, language: str = "en") -> Music:
        return ep_discovery.parse_music_info(
            await self.detail(music_id, language=language), music_id=music_id
        )

    async def download(
        self,
        music_id: str,
        folder: str | Path = ".",
        *,
        filename: str | None = None,
        music: Music | None = None,
        overwrite: bool = True,
        progress_callback: Callable[[int, int | None], Any] | None = None,
    ) -> Path:
        music = music or await self.info(music_id)
        if not music.play_url:
            raise exceptions.InvalidResponse(f"music {music_id} has no play_url")
        out_dir = Path(folder)
        out_dir.mkdir(parents=True, exist_ok=True)
        stem = filename or music.id
        out_path = out_dir / (stem if stem.endswith(".mp3") else f"{stem}.mp3")
        if not overwrite and out_path.exists() and out_path.stat().st_size > 0:
            return out_path
        await self.http.stream_to_file(
            music.play_url,
            out_path,
            headers={
                "User-Agent": self.http.ua,
                "Referer": config.ROOT_REFERER,
                "Accept": "*/*",
            },
            timeout=config.DEFAULT_TIMEOUT * 2,
            progress_callback=progress_callback,
        )
        return out_path

    async def videos(
        self, music_id: str, *, count: int = 30, cursor: int = 0
    ) -> tuple[list[Video], int, bool]:
        data = await self.http.execute(
            ep_discovery.build_music_videos(music_id, count=count, cursor=cursor)
        )
        return ep_users.parse_video_list_page(data)

    async def iter_videos(
        self,
        music_id: str,
        *,
        amount: int = 0,
        page_size: int = 30,
        max_pages: int | None = None,
    ) -> AsyncIterator[Video]:
        async for v in async_paginate(
            lambda cur: self.videos(music_id, count=page_size, cursor=cur),
            amount=amount,
            max_pages=max_pages,
            key=_id_key,
        ):
            yield v


class AsyncFeedService:
    """Native async feeds, video metadata, streaming downloads, and subtitles."""

    def __init__(self, http: AsyncHttpClient, *, music: AsyncMusicService | None = None):
        self.http = http
        self.music = music if music is not None else AsyncMusicService(http)

    async def fyp(self, *, count: int = 6) -> list[Video]:
        return ep_feeds.parse_video_list(await self.http.execute(ep_feeds.build_fyp(count=count)))

    async def preload(self, *, count: int = 3) -> list[Video]:
        return ep_feeds.parse_video_list(
            await self.http.execute(ep_feeds.build_preload(count=count))
        )

    async def following_feed(self, *, count: int = 12) -> list[Video]:
        return ep_feeds.parse_video_list(
            await self.http.execute(ep_feeds.build_following_feed(count=count))
        )

    async def explore_categories(self) -> list[ExploreCategory]:
        return ep_discovery.parse_explore_categories(
            await self.http.execute(ep_discovery.build_explore_categories())
        )

    async def explore(
        self, category_type: int | str = 120, *, count: int = 16
    ) -> tuple[list[Video], bool]:
        cat_id: int
        if isinstance(category_type, str) and not category_type.strip().isdigit():
            needle = category_type.strip().lower()
            cats = await self.explore_categories()
            match = next((c for c in cats if needle in c.name.lower()), None)
            if match is None:
                raise exceptions.NotFound(f"explore category {category_type!r} not found")
            cat_id = match.type
        else:
            cat_id = int(category_type)
        return ep_discovery.parse_explore_videos(
            await self.http.execute(
                ep_discovery.build_explore_videos(category_type=cat_id, count=count)
            )
        )

    async def resolve_video_id(self, video_id_or_url: str) -> str:
        s = str(video_id_or_url).strip()
        try:
            return extract_video_id(s)
        except ValueError:
            pass
        if s.startswith(("http://", "https://")) and "tiktok.com" in s.lower():
            r = await self.http.raw_request(
                "GET",
                s,
                headers={"User-Agent": self.http.ua, "Accept": "text/html"},
                allow_redirects=True,
                timeout=config.DEFAULT_TIMEOUT,
            )
            return extract_video_id(str(r.url))
        raise ValueError(f"Could not extract TikTok video ID from: {video_id_or_url!r}")

    async def related(self, aweme_id: str, *, count: int = 16) -> list[Video]:
        video_id = await self.resolve_video_id(aweme_id)
        return ep_feeds.parse_video_list(
            await self.http.execute(ep_feeds.build_related(video_id, count=count))
        )

    async def video_info(self, video_id_or_url: str) -> Video:
        video_id = await self.resolve_video_id(video_id_or_url)
        try:
            data = await self.http.execute(ep_feeds.build_video_info(video_id))
            return ep_feeds.parse_video_info(data, video_id=video_id)
        except (exceptions.InvalidResponse, exceptions.SignatureError, exceptions.RateLimited) as api_err:
            try:
                r = await self.http.raw_request(
                    "GET",
                    ep_hydration.video_page_html_url(video_id),
                    headers={"User-Agent": self.http.ua, "Accept": "text/html"},
                    allow_redirects=True,
                    timeout=config.DEFAULT_TIMEOUT,
                )
                return ep_hydration.parse_video_info_html(r.text, video_id=video_id)
            except (exceptions.NotFound, exceptions.PrivateAccount):
                raise
            except Exception:
                raise api_err from None

    async def video_download(
        self,
        video_id_or_url: str,
        folder: str | Path = ".",
        *,
        filename: str | None = None,
        video: Video | None = None,
        overwrite: bool = True,
        progress_callback: Callable[[int, int | None], Any] | None = None,
    ) -> Path:
        video = video or await self.video_info(video_id_or_url)
        out_dir = Path(folder)
        out_dir.mkdir(parents=True, exist_ok=True)
        stem = filename or video.id
        out_path = out_dir / (stem if stem.endswith(".mp4") else f"{stem}.mp4")
        if not overwrite and out_path.exists() and out_path.stat().st_size > 0:
            return out_path

        candidates = ep_feeds.select_video_download_urls(video)
        last_err = "no candidates tried"
        headers = {
            "User-Agent": self.http.ua,
            "Referer": config.ROOT_REFERER,
            "Accept": "*/*",
        }
        for url in candidates:
            try:
                await self.http.stream_to_file(
                    url,
                    out_path,
                    headers=headers,
                    timeout=config.DEFAULT_TIMEOUT * 3,
                    progress_callback=progress_callback,
                    validator=lambda head: b"ftyp" in head[:64],
                )
                return out_path
            except exceptions.TikTokError as exc:
                last_err = str(exc)
        raise exceptions.InvalidResponse(f"video download failed ({last_err})")

    async def photo_download(
        self,
        video_id_or_url: str,
        folder: str | Path = ".",
        *,
        include_audio: bool = False,
        video: Video | None = None,
        overwrite: bool = True,
    ) -> list[Path]:
        video = video or await self.video_info(video_id_or_url)
        if not video.images:
            raise exceptions.InvalidResponse(f"post {video.id} is not a photo carousel (0 images)")
        out_dir = Path(folder) / video.id
        out_dir.mkdir(parents=True, exist_ok=True)
        saved: list[Path] = []
        headers = {
            "User-Agent": self.http.ua,
            "Referer": config.ROOT_REFERER,
            "Accept": "image/*,*/*",
        }
        for idx, img_url in enumerate(video.images, 1):
            r = await self.http.raw_request(
                "GET",
                img_url,
                headers=headers,
                timeout=config.DEFAULT_TIMEOUT * 2,
                ingest_cookies=False,
            )
            if r.status_code != 200 or not r.content:
                raise exceptions.InvalidResponse(
                    f"photo slide {idx} download failed (status {r.status_code})"
                )
            ct = (r.headers.get("content-type") or "").lower()
            ext = ".webp" if "webp" in ct else (".png" if "png" in ct else ".jpg")
            p = out_dir / f"{idx:02d}{ext}"
            if overwrite or not p.exists() or p.stat().st_size == 0:
                p.write_bytes(r.content)
            saved.append(p)
        if include_audio and video.music and (
            video.music.play_url or (video.music.id and video.music.id != "0")
        ):
            saved.append(
                await self.music.download(
                    video.music.id,
                    folder=out_dir,
                    filename="audio.mp3",
                    music=video.music if video.music.play_url else None,
                    overwrite=overwrite,
                )
            )
        return saved

    async def subtitles(
        self,
        video_id_or_url: str,
        *,
        language: str | None = None,
        video: Video | None = None,
    ) -> tuple[str, str]:
        video = video or await self.video_info(video_id_or_url)
        chosen = ep_feeds.select_subtitle(video, language=language)
        r = await self.http.raw_request(
            "GET",
            chosen.url,
            headers={"User-Agent": self.http.ua, "Referer": config.ROOT_REFERER},
            timeout=config.DEFAULT_TIMEOUT,
            ingest_cookies=False,
        )
        if r.status_code != 200 or not r.text:
            raise exceptions.InvalidResponse(f"subtitle download failed (status {r.status_code})")
        return chosen.language, r.text

    async def transcript(self, video_id_or_url: str, *, language: str | None = None) -> str:
        _, vtt = await self.subtitles(video_id_or_url, language=language)
        return ep_feeds.parse_webvtt_transcript(vtt)


class AsyncCommentService:
    """Native async comments and replies."""

    def __init__(self, http: AsyncHttpClient, *, feeds: AsyncFeedService | None = None):
        self.http = http
        self.feeds = feeds if feeds is not None else AsyncFeedService(http)

    async def _resolve(self, aweme_id_or_url: str) -> str:
        s = str(aweme_id_or_url).strip()
        return s if s.isdigit() else await self.feeds.resolve_video_id(s)

    async def list(
        self, aweme_id: str, *, count: int = 20, cursor: int = 0
    ) -> tuple[builtins.list[Comment], int, bool]:
        video_id = await self._resolve(aweme_id)
        data = await self.http.execute(
            ep_comments.build_comments(video_id, count=count, cursor=cursor)
        )
        return ep_comments.parse_comments_page(data)

    async def iter_list(
        self,
        aweme_id: str,
        *,
        amount: int = 0,
        page_size: int = 20,
        max_pages: int | None = None,
    ) -> AsyncIterator[Comment]:
        video_id = await self._resolve(aweme_id)
        async for c in async_paginate(
            lambda cur: self.list(video_id, count=page_size, cursor=cur),
            amount=amount,
            max_pages=max_pages,
            key=_cid_key,
        ):
            yield c

    async def replies(
        self, aweme_id: str, comment_id: str, *, count: int = 20, cursor: int = 0
    ) -> tuple[builtins.list[Comment], int, bool]:
        video_id = await self._resolve(aweme_id)
        data = await self.http.execute(
            ep_comments.build_comment_replies(video_id, comment_id, count=count, cursor=cursor)
        )
        return ep_comments.parse_comments_page(data)

    async def iter_replies(
        self,
        aweme_id: str,
        comment_id: str,
        *,
        amount: int = 0,
        page_size: int = 20,
        max_pages: int | None = None,
    ) -> AsyncIterator[Comment]:
        video_id = await self._resolve(aweme_id)
        async for c in async_paginate(
            lambda cur: self.replies(video_id, comment_id, count=page_size, cursor=cur),
            amount=amount,
            max_pages=max_pages,
            key=_cid_key,
        ):
            yield c

    async def publish(
        self,
        aweme_id: str,
        text: str,
        *,
        reply_id: str | None = None,
        check: bool = False,
    ) -> dict[str, Any]:
        video_id = await self._resolve(aweme_id)
        data = await self.http.execute(
            ep_comments.build_comment_publish(video_id, text, reply_id=reply_id)
        )
        if check:
            ep_interact.check_action_response(data, action="comment")
        return data

    async def delete(self, *, cid: str, aweme_id: str, check: bool = False) -> dict[str, Any]:
        video_id = await self._resolve(aweme_id)
        data = await self.http.execute(
            ep_comments.build_comment_delete(cid=cid, video_id=video_id)
        )
        if check:
            ep_interact.check_action_response(data, action="comment_delete")
        return data

    async def like(self, *, cid: str, aweme_id: str, check: bool = False) -> dict[str, Any]:
        video_id = await self._resolve(aweme_id)
        data = await self.http.execute(
            ep_comments.build_comment_digg(cid=cid, video_id=video_id, digg_type=1)
        )
        if check:
            ep_interact.check_action_response(data, action="comment_like")
        return data

    async def unlike(self, *, cid: str, aweme_id: str, check: bool = False) -> dict[str, Any]:
        video_id = await self._resolve(aweme_id)
        data = await self.http.execute(
            ep_comments.build_comment_digg(cid=cid, video_id=video_id, digg_type=2)
        )
        if check:
            ep_interact.check_action_response(data, action="comment_unlike")
        return data


class AsyncInteractService:
    """Native async likes, follows, favorites, and video delete/visibility commits."""

    def __init__(
        self,
        http: AsyncHttpClient,
        *,
        users: AsyncUserService | None = None,
        feeds: AsyncFeedService | None = None,
    ):
        self.http = http
        self.users = users if users is not None else AsyncUserService(http)
        self.feeds = feeds if feeds is not None else AsyncFeedService(http)

    async def _resolve_video(self, aweme_id_or_url: str) -> str:
        s = str(aweme_id_or_url).strip()
        return s if s.isdigit() else await self.feeds.resolve_video_id(s)

    async def _resolve_follow_target(
        self,
        username: str | None = None,
        *,
        user_id: str | None = None,
        sec_user_id: str | None = None,
    ) -> tuple[str, str]:
        if user_id and sec_user_id:
            return user_id, sec_user_id
        if username:
            u = await self.users.detail(unique_id=username.strip().lstrip("@"))
            return u.id, u.sec_uid
        if sec_user_id and not user_id:
            u = await self.users.detail(sec_uid=sec_user_id)
            return u.id, u.sec_uid
        raise ValueError("Provide a username, or both user_id and sec_user_id")

    async def like(self, aweme_id: str, *, check: bool = False) -> dict[str, Any]:
        video_id = await self._resolve_video(aweme_id)
        data = await self.http.execute(ep_interact.build_item_digg(video_id, digg_type=1))
        if check:
            ep_interact.check_action_response(data, action="like")
        return data

    async def unlike(self, aweme_id: str, *, check: bool = False) -> dict[str, Any]:
        video_id = await self._resolve_video(aweme_id)
        data = await self.http.execute(ep_interact.build_item_digg(video_id, digg_type=0))
        if check:
            ep_interact.check_action_response(data, action="unlike")
        return data

    async def follow(
        self,
        username: str | None = None,
        *,
        user_id: str | None = None,
        sec_user_id: str | None = None,
        check: bool = False,
    ) -> dict[str, Any]:
        uid, sec = await self._resolve_follow_target(
            username, user_id=user_id, sec_user_id=sec_user_id
        )
        data = await self.http.execute(
            ep_interact.build_follow_user(user_id=uid, sec_user_id=sec, action_type=1)
        )
        if check:
            ep_interact.check_action_response(data, action="follow")
        return data

    async def unfollow(
        self,
        username: str | None = None,
        *,
        user_id: str | None = None,
        sec_user_id: str | None = None,
        check: bool = False,
    ) -> dict[str, Any]:
        uid, sec = await self._resolve_follow_target(
            username, user_id=user_id, sec_user_id=sec_user_id
        )
        data = await self.http.execute(
            ep_interact.build_follow_user(user_id=uid, sec_user_id=sec, action_type=0)
        )
        if check:
            ep_interact.check_action_response(data, action="unfollow")
        return data

    async def favorite(
        self, aweme_id: str, *, sec_uid: str | None = None, check: bool = False
    ) -> dict[str, Any]:
        video_id = await self._resolve_video(aweme_id)
        resolved_sec = sec_uid or (await self.feeds.video_info(video_id)).author.sec_uid
        data = await self.http.execute(
            ep_interact.build_item_collect(video_id, sec_uid=resolved_sec, action=1)
        )
        if check:
            ep_interact.check_action_response(data, action="favorite")
        return data

    async def unfavorite(
        self, aweme_id: str, *, sec_uid: str | None = None, check: bool = False
    ) -> dict[str, Any]:
        video_id = await self._resolve_video(aweme_id)
        resolved_sec = sec_uid or (await self.feeds.video_info(video_id)).author.sec_uid
        data = await self.http.execute(
            ep_interact.build_item_collect(video_id, sec_uid=resolved_sec, action=2)
        )
        if check:
            ep_interact.check_action_response(data, action="unfavorite")
        return data

    async def delete_video(self, aweme_id: str, *, check: bool = False) -> dict[str, Any]:
        video_id = await self._resolve_video(aweme_id)
        data = await self.http.execute(ep_interact.build_delete_video(video_id))
        if check:
            ep_interact.check_action_response(data, action="delete_video")
        return data

    async def visibility(
        self, aweme_id: str, *, visibility: int, check: bool = False
    ) -> dict[str, Any]:
        video_id = await self._resolve_video(aweme_id)
        data = await self.http.execute(
            ep_interact.build_modify_visibility(video_id, visibility=visibility)
        )
        if check:
            ep_interact.check_action_response(data, action="visibility")
        return data

    async def repost(
        self, aweme_id: str, *, text: str = "", check: bool = False
    ) -> dict[str, Any]:
        video_id = await self._resolve_video(aweme_id)
        data = await self.http.execute(ep_interact.build_repost_publish(video_id, text=text))
        if check:
            ep_interact.check_action_response(data, action="repost")
        return data

    async def unrepost(self, aweme_id: str, *, check: bool = False) -> dict[str, Any]:
        video_id = await self._resolve_video(aweme_id)
        data = await self.http.execute(ep_interact.build_repost_delete(video_id))
        if check:
            ep_interact.check_action_response(data, action="unrepost")
        return data


class AsyncSearchService:
    """Native async video and user search."""

    def __init__(self, http: AsyncHttpClient):
        self.http = http

    async def general(self, keyword: str, *, cursor: int = 0, count: int = 12) -> dict[str, Any]:
        return await self.http.execute(
            ep_discovery.build_search_general(keyword, cursor=cursor, count=count)
        )

    async def videos(
        self, keyword: str, *, cursor: int = 0, count: int = 12
    ) -> tuple[list[Video], int, bool]:
        return ep_discovery.parse_search_videos_page(
            await self.general(keyword, cursor=cursor, count=count)
        )

    async def iter_videos(
        self,
        keyword: str,
        *,
        amount: int = 0,
        page_size: int = 12,
        max_pages: int | None = None,
    ) -> AsyncIterator[Video]:
        async for v in async_paginate(
            lambda cur: self.videos(keyword, cursor=cur, count=page_size),
            amount=amount,
            max_pages=max_pages,
            key=_id_key,
        ):
            yield v

    async def users_raw(self, keyword: str, *, cursor: int = 0, count: int = 12) -> dict[str, Any]:
        return await self.http.execute(
            ep_discovery.build_search_users(keyword, cursor=cursor, count=count)
        )

    async def users(
        self, keyword: str, *, cursor: int = 0, count: int = 12
    ) -> tuple[list[User], int, bool]:
        return ep_discovery.parse_search_users_page(
            await self.users_raw(keyword, cursor=cursor, count=count)
        )

    async def iter_users(
        self,
        keyword: str,
        *,
        amount: int = 0,
        page_size: int = 12,
        max_pages: int | None = None,
    ) -> AsyncIterator[User]:
        async for u in async_paginate(
            lambda cur: self.users(keyword, cursor=cur, count=page_size),
            amount=amount,
            max_pages=max_pages,
            key=_id_key,
        ):
            yield u

    async def suggest(self, keyword: str) -> list[SearchSuggestion]:
        return ep_discovery.parse_search_suggest(
            await self.http.execute(ep_discovery.build_search_suggest(keyword))
        )


class AsyncHashtagService:
    """Native async hashtag metadata and videos."""

    def __init__(self, http: AsyncHttpClient):
        self.http = http

    async def detail(self, name: str) -> dict[str, Any]:
        return await self.http.execute(ep_discovery.build_hashtag_detail(name))

    async def info(self, name: str) -> HashtagDetail:
        return ep_discovery.parse_hashtag_info(await self.detail(name), name=name)

    async def resolve_id(self, challenge_id_or_name: str) -> str:
        cid = challenge_id_or_name.strip().lstrip("#")
        if cid.isdigit():
            return cid
        return ep_discovery.extract_challenge_id(
            await self.detail(cid), raw_name=challenge_id_or_name
        )

    async def videos(
        self, challenge_id: str, *, count: int = 30, cursor: int = 0
    ) -> tuple[list[Video], int, bool]:
        cid = await self.resolve_id(challenge_id)
        data = await self.http.execute(
            ep_discovery.build_hashtag_videos(cid, count=count, cursor=cursor)
        )
        return ep_users.parse_video_list_page(data)

    async def iter_videos(
        self,
        challenge_id_or_name: str,
        *,
        amount: int = 0,
        page_size: int = 30,
        max_pages: int | None = None,
    ) -> AsyncIterator[Video]:
        cid = await self.resolve_id(challenge_id_or_name)
        async for v in async_paginate(
            lambda cur: self.videos(cid, count=page_size, cursor=cur),
            amount=amount,
            max_pages=max_pages,
            key=_id_key,
        ):
            yield v


class AsyncDirectService:
    """Native async Direct Messages (ByteDance IM protobuf + contact relations)."""

    def __init__(
        self,
        http: AsyncHttpClient,
        *,
        get_im_host: Callable[[], str] | None = None,
        get_device_id: Callable[[], str] | None = None,
    ):
        self.http = http
        self._get_im_host = get_im_host
        self._get_device_id = get_device_id

    def _im_host(self, im_host: str | None) -> str:
        if im_host:
            return im_host
        if self._get_im_host is not None:
            return self._get_im_host()
        return "im-api-sg.tiktok.com"

    def _device_id(self) -> str:
        if self._get_device_id is not None:
            return self._get_device_id()
        return self.http.device_id or ""

    async def relations(
        self,
        *,
        count: int = 30,
        min_time: int = 0,
        max_time: int = 0,
        source: str = "share",
        with_fstatus: int = 1,
    ) -> dict[str, Any]:
        return await self.http.execute(
            ep_direct.build_direct_relations(
                count=count,
                min_time=min_time,
                max_time=max_time,
                source=source,
                with_fstatus=with_fstatus,
            )
        )

    async def post_proto(
        self, path: str, protobuf_body: bytes, *, im_host: str | None = None
    ) -> bytes:
        host = self._im_host(im_host)
        r = await self.http.raw_request(
            "POST",
            f"https://{host}{path}",
            data=protobuf_body,
            headers={
                "User-Agent": self.http.ua,
                "Referer": f"{config.API_BASE}/messages",
                "Origin": config.API_BASE,
                "Content-Type": "application/x-protobuf",
                "Accept": "application/x-protobuf",
            },
            timeout=config.DEFAULT_TIMEOUT,
            repeatable=path in ep_direct.IM_READ_PATHS,
        )
        if r.status_code in (401, 403):
            raise exceptions.AuthError(f"IM auth error ({r.status_code})")
        if r.status_code != 200:
            raise exceptions.InvalidResponse(f"IM request failed (status {r.status_code})")
        return bytes(r.content)

    async def inbox_raw(self, protobuf_body: bytes, *, im_host: str | None = None) -> bytes:
        return await self.post_proto(
            ep_direct.IM_PATH_INBOX_COMBO, protobuf_body, im_host=im_host
        )

    async def inbox(
        self,
        *,
        inbox_types: tuple[int, ...] = (0, 1),
        cursor: int = 0,
        limit: int = 50,
        im_host: str | None = None,
    ) -> IMResponse:
        envelope = ep_direct.build_im_inbox_envelope(
            device_id=self._device_id(),
            device_platform=self.http.device.device_platform,
            inbox_types=inbox_types,
            cursor=cursor,
            limit=limit,
        )
        return decode_response_envelope(
            await self.post_proto(ep_direct.IM_PATH_INBOX_COMBO, envelope, im_host=im_host)
        )

    async def conversations(
        self,
        *,
        sort_type: int = SORT_ACTIVE_TIME,
        cursor: int = 0,
        con_type: int | None = None,
        limit: int = 50,
        inbox_type: int = 0,
        im_host: str | None = None,
    ) -> IMResponse:
        envelope = ep_direct.build_im_conversations_envelope(
            device_id=self._device_id(),
            device_platform=self.http.device.device_platform,
            sort_type=sort_type,
            cursor=cursor,
            con_type=con_type,
            limit=limit,
            inbox_type=inbox_type,
        )
        return decode_response_envelope(
            await self.post_proto(ep_direct.IM_PATH_CONVERSATIONS, envelope, im_host=im_host)
        )

    async def conversation_info(
        self,
        conversation_id: str,
        *,
        conversation_short_id: int,
        conversation_type: int = CONV_TYPE_ONE_TO_ONE,
        inbox_type: int = 0,
        im_host: str | None = None,
    ) -> IMResponse:
        envelope = ep_direct.build_im_conversation_info_envelope(
            device_id=self._device_id(),
            device_platform=self.http.device.device_platform,
            conversation_id=conversation_id,
            conversation_short_id=conversation_short_id,
            conversation_type=conversation_type,
            inbox_type=inbox_type,
        )
        return decode_response_envelope(
            await self.post_proto(ep_direct.IM_PATH_CONVERSATION_INFO, envelope, im_host=im_host)
        )

    async def create_conversation(
        self,
        participants: builtins.list[int],
        *,
        conversation_type: int = CONV_TYPE_ONE_TO_ONE,
        persistent: bool = True,
        idempotent_id: str = "",
        name: str = "",
        avatar_uri: str = "",
        description: str = "",
        inbox_type: int = 0,
        im_host: str | None = None,
    ) -> IMResponse:
        envelope = ep_direct.build_im_create_conversation_envelope(
            device_id=self._device_id(),
            device_platform=self.http.device.device_platform,
            participants=participants,
            conversation_type=conversation_type,
            persistent=persistent,
            idempotent_id=idempotent_id,
            name=name,
            avatar_uri=avatar_uri,
            description=description,
            inbox_type=inbox_type,
        )
        return decode_response_envelope(
            await self.post_proto(ep_direct.IM_PATH_CREATE_CONVERSATION, envelope, im_host=im_host)
        )

    async def messages(
        self,
        conversation_id: str,
        *,
        conversation_short_id: int,
        conversation_type: int = CONV_TYPE_ONE_TO_ONE,
        anchor_index: int = 0,
        limit: int = 50,
        im_host: str | None = None,
    ) -> IMResponse:
        envelope = ep_direct.build_im_messages_envelope(
            device_id=self._device_id(),
            device_platform=self.http.device.device_platform,
            conversation_id=conversation_id,
            conversation_short_id=conversation_short_id,
            conversation_type=conversation_type,
            anchor_index=anchor_index,
            limit=limit,
        )
        return decode_response_envelope(
            await self.post_proto(ep_direct.IM_PATH_MESSAGES, envelope, im_host=im_host)
        )

    async def send(
        self,
        conversation_id: str,
        text: str,
        *,
        conversation_short_id: int,
        conversation_type: int = CONV_TYPE_ONE_TO_ONE,
        message_type: int = 7,
        ticket: str = "",
        client_message_id: str | None = None,
        im_host: str | None = None,
    ) -> IMResponse:
        envelope = ep_direct.build_im_send_envelope(
            device_id=self._device_id(),
            device_platform=self.http.device.device_platform,
            conversation_id=conversation_id,
            conversation_short_id=conversation_short_id,
            text=text,
            conversation_type=conversation_type,
            message_type=message_type,
            ticket=ticket,
            client_message_id=client_message_id,
        )
        return decode_response_envelope(
            await self.post_proto(ep_direct.IM_PATH_SEND, envelope, im_host=im_host)
        )

    async def mark_read(
        self,
        conversation_id: str,
        *,
        conversation_short_id: int,
        conversation_type: int = CONV_TYPE_ONE_TO_ONE,
        read_message_index: int = 0,
        read_message_index_v2: int = 0,
        server_message_id: int = 0,
        ticket: str = "",
        inbox_type: int = 0,
        im_host: str | None = None,
    ) -> IMResponse:
        envelope = ep_direct.build_im_mark_read_envelope(
            device_id=self._device_id(),
            device_platform=self.http.device.device_platform,
            conversation_id=conversation_id,
            conversation_short_id=conversation_short_id,
            conversation_type=conversation_type,
            read_message_index=read_message_index,
            read_message_index_v2=read_message_index_v2,
            server_message_id=server_message_id,
            ticket=ticket,
            inbox_type=inbox_type,
        )
        return decode_response_envelope(
            await self.post_proto(ep_direct.IM_PATH_MARK_READ, envelope, im_host=im_host)
        )

    async def delete_conversation(
        self,
        conversation_id: str,
        *,
        conversation_short_id: int,
        conversation_type: int = CONV_TYPE_ONE_TO_ONE,
        last_message_index: int = 0,
        inbox_type: int = 0,
        im_host: str | None = None,
    ) -> IMResponse:
        envelope = ep_direct.build_im_delete_conversation_envelope(
            device_id=self._device_id(),
            device_platform=self.http.device.device_platform,
            conversation_id=conversation_id,
            conversation_short_id=conversation_short_id,
            conversation_type=conversation_type,
            last_message_index=last_message_index,
            inbox_type=inbox_type,
        )
        return decode_response_envelope(
            await self.post_proto(ep_direct.IM_PATH_DELETE_CONVERSATION, envelope, im_host=im_host)
        )

    async def delete_message(
        self,
        conversation_id: str,
        *,
        conversation_short_id: int,
        message_id: int,
        conversation_type: int = CONV_TYPE_ONE_TO_ONE,
        inbox_type: int = 0,
        im_host: str | None = None,
    ) -> IMResponse:
        envelope = ep_direct.build_im_delete_message_envelope(
            device_id=self._device_id(),
            device_platform=self.http.device.device_platform,
            conversation_id=conversation_id,
            conversation_short_id=conversation_short_id,
            message_id=message_id,
            conversation_type=conversation_type,
            inbox_type=inbox_type,
        )
        return decode_response_envelope(
            await self.post_proto(ep_direct.IM_PATH_DELETE_MESSAGE, envelope, im_host=im_host)
        )

    async def recall_message(
        self,
        conversation_id: str,
        *,
        conversation_short_id: int,
        server_message_id: int,
        conversation_type: int = CONV_TYPE_ONE_TO_ONE,
        inbox_type: int = 0,
        im_host: str | None = None,
    ) -> IMResponse:
        envelope = ep_direct.build_im_recall_message_envelope(
            device_id=self._device_id(),
            device_platform=self.http.device.device_platform,
            conversation_id=conversation_id,
            conversation_short_id=conversation_short_id,
            server_message_id=server_message_id,
            conversation_type=conversation_type,
            inbox_type=inbox_type,
        )
        return decode_response_envelope(
            await self.post_proto(ep_direct.IM_PATH_RECALL_MESSAGE, envelope, im_host=im_host)
        )

    async def react(
        self,
        conversation_id: str,
        *,
        conversation_short_id: int,
        server_message_id: int,
        key: str,
        value: str = "",
        remove: bool = False,
        reaction_type: int = REACTION_TYPE_EMOJI,
        idempotent_id: str = "",
        client_message_id: str = "",
        conversation_type: int = CONV_TYPE_ONE_TO_ONE,
        ticket: str = "",
        inbox_type: int = 0,
        im_host: str | None = None,
    ) -> IMResponse:
        envelope = ep_direct.build_im_react_envelope(
            device_id=self._device_id(),
            device_platform=self.http.device.device_platform,
            conversation_id=conversation_id,
            conversation_short_id=conversation_short_id,
            server_message_id=server_message_id,
            key=key,
            value=value,
            remove=remove,
            reaction_type=reaction_type,
            idempotent_id=idempotent_id,
            client_message_id=client_message_id,
            conversation_type=conversation_type,
            ticket=ticket,
            inbox_type=inbox_type,
        )
        return decode_response_envelope(
            await self.post_proto(ep_direct.IM_PATH_SET_PROPERTY, envelope, im_host=im_host)
        )

    async def typing(
        self,
        conversation_id: str,
        *,
        conversation_short_id: int,
        typing: bool = True,
        conversation_type: int = CONV_TYPE_ONE_TO_ONE,
        scene: int = INPUT_SCENE_UNKNOWN,
        stay_time: int = 0,
        inbox_type: int = 0,
        im_host: str | None = None,
    ) -> IMResponse:
        envelope = ep_direct.build_im_typing_envelope(
            device_id=self._device_id(),
            device_platform=self.http.device.device_platform,
            conversation_id=conversation_id,
            conversation_short_id=conversation_short_id,
            typing=typing,
            conversation_type=conversation_type,
            scene=scene,
            stay_time=stay_time,
            inbox_type=inbox_type,
        )
        return decode_response_envelope(
            await self.post_proto(ep_direct.IM_PATH_INPUT_STATUS, envelope, im_host=im_host)
        )


class AsyncLiveService:
    """Native async TikTok LIVE room info, batch checks, gifts, search, and Webcast event polling."""

    def __init__(self, http: AsyncHttpClient):
        self.http = http

    async def _webcast_get_json(self, url: str, *, label: str) -> dict[str, Any]:
        r = await self.http.raw_request(
            "GET",
            url,
            headers={"User-Agent": self.http.ua, "Referer": f"{config.API_BASE}/live"},
            timeout=config.DEFAULT_TIMEOUT,
            ingest_cookies=False,
        )
        if r.status_code != 200 or not r.text.startswith("{"):
            raise exceptions.InvalidResponse(
                f"{label} failed (status {r.status_code}): {r.text[:200]}"
            )
        parsed = r.json()
        return parsed if isinstance(parsed, dict) else {}

    async def user_room(self, unique_id: str, *, source_type: int = 54) -> LiveRoom:
        data = await self.http.execute(
            ep_live.build_live_user_room(unique_id, source_type=source_type)
        )
        return ep_live.parse_live_user_room(data, unique_id=unique_id)

    async def is_live(self, unique_id: str) -> bool:
        return (await self.user_room(unique_id)).is_live

    async def room_info(self, room_id: str) -> LiveRoom:
        data = await self._webcast_get_json(
            ep_live.webcast_room_info_url(room_id), label="webcast room info"
        )
        return ep_live.parse_webcast_room_info(data, room_id=room_id)

    async def rooms_info(self, room_ids: str | Iterable[str]) -> dict[str, LiveRoom]:
        data = await self._webcast_get_json(
            ep_live.webcast_mget_room_info_url(room_ids), label="webcast mget_info"
        )
        return ep_live.parse_webcast_mget_room_info(data)

    async def check_alive(self, room_ids: str | Iterable[str]) -> dict[str, bool]:
        data = await self._webcast_get_json(
            ep_live.webcast_check_alive_url(room_ids), label="webcast check_alive"
        )
        return ep_live.parse_webcast_check_alive(data)

    async def gift_list(self, room_id: str) -> builtins.list[LiveGift]:
        data = await self._webcast_get_json(
            ep_live.webcast_gift_list_url(room_id), label="webcast gift list"
        )
        return ep_live.parse_webcast_gift_list(data)

    async def _resolve_room_id(self, room_id_or_username: str) -> str:
        s = str(room_id_or_username).strip()
        if s.isdigit():
            return s
        room = await self.user_room(s)
        if not room.room_id:
            raise exceptions.NotFound(f"No active LIVE room found for {room_id_or_username!r}")
        return room.room_id

    async def poll_messages(
        self,
        room_id: str,
        *,
        cursor: str = "",
        internal_ext: str = "",
        fetch_rule: int = 1,
        last_rtt: int = 0,
        user_id: str = "",
        history_comment_count: int = 6,
        sign: bool = True,
        extra_params: dict[str, Any] | None = None,
    ) -> WebcastFetchResult:
        rid = await self._resolve_room_id(room_id)
        base_params = (
            self.http._base_params(from_page="live")
            if hasattr(self.http, "_base_params")
            else None
        )
        url = ep_live.webcast_im_fetch_url(
            rid,
            cursor=cursor,
            internal_ext=internal_ext,
            fetch_rule=fetch_rule,
            last_rtt=last_rtt,
            device_id=self.http.device_id or "",
            user_id=user_id,
            history_comment_count=history_comment_count,
            base_params=base_params,
            extra_params=extra_params,
        )
        if sign and hasattr(self.http, "signer") and self.http.signer is not None:
            url = await asyncio.to_thread(self.http.signer.sign, url)
        r = await self.http.raw_request(
            "GET",
            url,
            headers={
                "User-Agent": self.http.ua,
                "Referer": f"{config.API_BASE}/live",
                "Origin": config.API_BASE,
                "Accept": "*/*",
            },
            timeout=config.DEFAULT_TIMEOUT,
            ingest_cookies=True,
        )
        if r.status_code in (401, 403):
            raise exceptions.AuthError(f"webcast im/fetch rejected (status {r.status_code})")
        if r.status_code != 200:
            raise exceptions.InvalidResponse(
                f"webcast im/fetch failed (status {r.status_code})"
            )
        raw = bytes(r.content)
        if not raw:
            return WebcastFetchResult()
        if raw[:1] in (b"{", b"<"):
            raise exceptions.InvalidResponse(
                f"webcast im/fetch returned non-protobuf payload: {r.text[:160]}"
            )
        return decode_webcast_fetch_result(raw)

    async def iter_events(
        self,
        room_id: str,
        *,
        max_polls: int = 10,
        poll_interval: float | None = None,
        cursor: str = "",
        internal_ext: str = "",
        fetch_rule: int = 1,
        user_id: str = "",
    ) -> AsyncIterator[LiveEvent]:
        rid = await self._resolve_room_id(room_id)
        cur = cursor
        ext = internal_ext
        seen_ids: set[int] = set()
        for poll_idx in range(max_polls):
            batch = await self.poll_messages(
                rid,
                cursor=cur,
                internal_ext=ext,
                fetch_rule=fetch_rule,
                user_id=user_id,
            )
            for ev in batch.events:
                if ev.msg_id and ev.msg_id in seen_ids:
                    continue
                if ev.msg_id:
                    seen_ids.add(ev.msg_id)
                yield ev
            if not batch.cursor and not batch.events:
                break
            cur = batch.cursor or cur
            ext = batch.internal_ext or ext
            if poll_idx + 1 < max_polls:
                wait_s = (
                    poll_interval
                    if poll_interval is not None
                    else max(batch.fetch_interval / 1000.0, 1.0)
                )
                if wait_s > 0:
                    await asyncio.sleep(wait_s)

    async def stream_events(
        self,
        room_id_or_username: str,
        *,
        max_events: int = 0,
        duration_s: float = 0.0,
        include_initial: bool = True,
        recv_timeout: float = 5.0,
        fallback_to_poll: bool = True,
    ) -> AsyncIterator[LiveEvent]:
        rid = await self._resolve_room_id(room_id_or_username)
        deadline = (time.monotonic() + duration_s) if duration_s > 0 else None
        yielded = 0
        seen_ids: set[int] = set()

        initial = await self.poll_messages(rid)
        if include_initial:
            for ev in initial.events:
                if ev.msg_id and ev.msg_id in seen_ids:
                    continue
                if ev.msg_id:
                    seen_ids.add(ev.msg_id)
                yield ev
                yielded += 1
                if max_events > 0 and yielded >= max_events:
                    return
                if deadline is not None and time.monotonic() >= deadline:
                    return

        if not initial.push_server:
            if not fallback_to_poll:
                return
            async for ev in self.iter_events(
                rid, cursor=initial.cursor, internal_ext=initial.internal_ext
            ):
                if ev.msg_id and ev.msg_id in seen_ids:
                    continue
                if ev.msg_id:
                    seen_ids.add(ev.msg_id)
                yield ev
                yielded += 1
                if max_events > 0 and yielded >= max_events:
                    return
                if deadline is not None and time.monotonic() >= deadline:
                    return
            return

        ws_url = ep_live.webcast_ws_url(
            push_server=initial.push_server,
            room_id=rid,
            cursor=initial.cursor,
            internal_ext=initial.internal_ext,
            route_params=initial.route_params,
            heartbeat_duration=initial.heartbeat_duration,
            ua=self.http.ua,
            app_language=self.http.device.app_language,
            browser_language=self.http.device.browser_language,
            browser_platform=self.http.device.browser_platform,
            tz_name=self.http.device.tz_name,
            screen_width=self.http.device.screen_width,
            screen_height=self.http.device.screen_height,
        )
        hb_interval = max((initial.heartbeat_duration or 10000) / 1000.0, 5.0)
        last_hb = time.monotonic()
        async with self.http.ws_connect(
            ws_url,
            headers={"User-Agent": self.http.ua, "Origin": config.API_BASE},
            timeout=config.DEFAULT_TIMEOUT,
        ) as ws:
            while True:
                now = time.monotonic()
                if deadline is not None and now >= deadline:
                    return
                if now - last_hb >= hb_interval:
                    with contextlib.suppress(Exception):
                        await ws.send_binary(encode_heartbeat_frame())
                    last_hb = now
                wait_t = recv_timeout
                if deadline is not None:
                    wait_t = min(wait_t, max(0.1, deadline - now))
                try:
                    raw_data, _flags = await asyncio.wait_for(ws.recv(), timeout=wait_t)
                except (TimeoutError, asyncio.TimeoutError):
                    continue
                except Exception as exc:
                    if "timed out" in str(exc).lower() or "timeout" in str(exc).lower():
                        continue
                    break
                if not raw_data:
                    continue
                frame = decode_push_frame(bytes(raw_data))
                parsed = decode_push_frame_payload(frame)
                if parsed is None:
                    continue
                if parsed.need_ack:
                    with contextlib.suppress(Exception):
                        await ws.send_binary(encode_ack_frame(frame.log_id, parsed.internal_ext))
                for ev in parsed.events:
                    if ev.msg_id and ev.msg_id in seen_ids:
                        continue
                    if ev.msg_id:
                        seen_ids.add(ev.msg_id)
                    yield ev
                    yielded += 1
                    if max_events > 0 and yielded >= max_events:
                        return

    async def send_chat(
        self,
        room_id: str,
        content: str,
        *,
        check: bool = False,
    ) -> dict[str, Any]:
        payload = ep_live.build_webcast_chat_payload(room_id, content)
        r = await self.http.raw_request(
            "POST",
            ep_live.webcast_chat_send_url(),
            data=urlencode(payload),
            headers={
                "User-Agent": self.http.ua,
                "Referer": f"{config.API_BASE}/live",
                "Origin": config.API_BASE,
                "Content-Type": "application/x-www-form-urlencoded",
            },
            timeout=config.DEFAULT_TIMEOUT,
            ingest_cookies=False,
        )
        if r.status_code in (401, 403):
            raise exceptions.AuthError(f"webcast chat rejected (status {r.status_code})")
        if r.status_code != 200 or not r.text.startswith("{"):
            raise exceptions.InvalidResponse(
                f"webcast chat failed (status {r.status_code}): {r.text[:200]}"
            )
        parsed = r.json()
        out = parsed if isinstance(parsed, dict) else {}
        if check:
            ep_interact.check_action_response(out, action="live_send_chat")
        return out

    async def search(
        self, keyword: str, *, cursor: int = 0, count: int = 12
    ) -> tuple[builtins.list[LiveRoom], int, bool]:
        data = await self.http.execute(
            ep_live.build_search_live(keyword, cursor=cursor, count=count)
        )
        return ep_live.parse_search_live_page(data)

    async def iter_search(
        self,
        keyword: str,
        *,
        amount: int = 0,
        page_size: int = 12,
        max_pages: int | None = None,
    ) -> AsyncIterator[LiveRoom]:
        async for r in async_paginate(
            lambda cur: self.search(keyword, cursor=cur, count=page_size),
            amount=amount,
            max_pages=max_pages,
            key=lambda room: room.room_id,
        ):
            yield r


@dataclass(frozen=True)
class AsyncServiceRegistry:
    """Symmetric, collision-free container of all native async domain services (`async_client.services`)."""

    users: AsyncUserService
    feeds: AsyncFeedService
    comments: AsyncCommentService
    interact: AsyncInteractService
    search: AsyncSearchService
    hashtags: AsyncHashtagService
    music: AsyncMusicService
    direct: AsyncDirectService
    live: AsyncLiveService

    @classmethod
    def from_http(
        cls,
        http: AsyncHttpClient,
        *,
        get_im_host: Callable[[], str] | None = None,
        get_device_id: Callable[[], str] | None = None,
    ) -> AsyncServiceRegistry:
        users = AsyncUserService(http)
        music = AsyncMusicService(http)
        feeds = AsyncFeedService(http, music=music)
        comments = AsyncCommentService(http, feeds=feeds)
        interact = AsyncInteractService(http, users=users, feeds=feeds)
        search = AsyncSearchService(http)
        hashtags = AsyncHashtagService(http)
        direct = AsyncDirectService(http, get_im_host=get_im_host, get_device_id=get_device_id)
        live = AsyncLiveService(http)
        return cls(
            users=users,
            feeds=feeds,
            comments=comments,
            interact=interact,
            search=search,
            hashtags=hashtags,
            music=music,
            direct=direct,
            live=live,
        )
