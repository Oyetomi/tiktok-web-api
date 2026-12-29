"""Synchronous and asynchronous music (sound) metadata and download services."""
from __future__ import annotations

from collections.abc import AsyncIterator, Callable, Iterator
from pathlib import Path
from typing import Any

from .. import config, exceptions
from ..async_http import AsyncHttpClient
from ..endpoints import discovery as ep_discovery
from ..endpoints import users as ep_users
from ..http import HttpClient
from ..pagination import async_paginate, paginate
from ..types import Music, Video
from ._common import async_exec_spec, exec_spec, id_key, resolve_ua


class MusicService:
    """Sound metadata, video listings by sound, and streaming MP3 download."""

    def __init__(
        self,
        http: HttpClient,
        *,
        get_ua: Callable[[], str | None] | None = None,
    ):
        self.http = http
        self._get_ua = get_ua

    def detail(self, music_id: str, *, language: str = "en") -> dict[str, Any]:
        return exec_spec(self.http, ep_discovery.build_music_detail(music_id, language=language))

    def info(self, music_id: str, *, language: str = "en") -> Music:
        data = self.detail(music_id, language=language)
        return ep_discovery.parse_music_info(data, music_id=music_id)

    def download(
        self,
        music_id: str,
        folder: str | Path = ".",
        *,
        filename: str | None = None,
        music: Music | None = None,
        overwrite: bool = True,
        progress_callback: Callable[[int, int | None], None] | None = None,
    ) -> Path:
        music = music or self.info(music_id)
        if not music.play_url:
            raise exceptions.InvalidResponse(f"music {music_id} has no play_url")
        out_dir = Path(folder)
        out_dir.mkdir(parents=True, exist_ok=True)
        stem = filename or music.id
        out_path = out_dir / (stem if stem.endswith(".mp3") else f"{stem}.mp3")
        if not overwrite and out_path.exists() and out_path.stat().st_size > 0:
            return out_path
        self.http.stream_to_file(
            music.play_url,
            out_path,
            headers={
                "User-Agent": resolve_ua(self.http, self._get_ua),
                "Referer": config.ROOT_REFERER,
                "Accept": "*/*",
            },
            timeout=config.DEFAULT_TIMEOUT * 2,
            progress_callback=progress_callback,
        )
        return out_path

    def videos(
        self, music_id: str, *, count: int = 30, cursor: int = 0
    ) -> tuple[list[Video], int, bool]:
        data = exec_spec(
            self.http, ep_discovery.build_music_videos(music_id, count=count, cursor=cursor)
        )
        return ep_users.parse_video_list_page(data)

    def iter_videos(
        self,
        music_id: str,
        *,
        amount: int = 0,
        page_size: int = 30,
        max_pages: int | None = None,
    ) -> Iterator[Video]:
        return paginate(
            lambda cur: self.videos(music_id, count=page_size, cursor=cur),
            amount=amount,
            max_pages=max_pages,
            key=id_key,
        )


class AsyncMusicService:
    """Native async sound metadata, video listings, and streaming MP3 download."""

    def __init__(
        self,
        http: AsyncHttpClient,
        *,
        get_ua: Callable[[], str | None] | None = None,
    ):
        self.http = http
        self._get_ua = get_ua

    async def detail(self, music_id: str, *, language: str = "en") -> dict[str, Any]:
        return await async_exec_spec(
            self.http, ep_discovery.build_music_detail(music_id, language=language)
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
                "User-Agent": resolve_ua(self.http, self._get_ua),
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
        data = await async_exec_spec(
            self.http, ep_discovery.build_music_videos(music_id, count=count, cursor=cursor)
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
            key=id_key,
        ):
            yield v
