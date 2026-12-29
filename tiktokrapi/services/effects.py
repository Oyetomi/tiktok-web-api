"""Synchronous and asynchronous effect (filter) services."""
from __future__ import annotations

from collections.abc import AsyncIterator, Callable, Iterator

from .. import config, exceptions
from ..async_http import AsyncHttpClient
from ..endpoints import discovery as ep_discovery
from ..extractors import extract_effect
from ..http import HttpClient
from ..pagination import async_paginate, paginate
from ..types import Effect, Video
from ..utils import extract_effect_id
from ._common import async_exec_spec, exec_spec, id_key, resolve_ua


class EffectService:
    """Effect (filter) details and the videos that use one."""

    def __init__(self, http: HttpClient, *, get_ua: Callable[[], str | None] | None = None):
        self.http = http
        self._get_ua = get_ua

    def resolve_id(self, effect: str) -> str:
        """The ID from an effect ID, a full link, or a short link."""
        link = str(effect).strip()
        try:
            return extract_effect_id(link)
        except ValueError:
            if not (link.startswith(("http://", "https://")) and "tiktok.com" in link.lower()):
                raise
        reply = self.http.raw_request(
            "GET",
            link,
            headers={"User-Agent": resolve_ua(self.http, self._get_ua), "Accept": "text/html"},
            allow_redirects=True,
            timeout=config.DEFAULT_TIMEOUT,
        )
        return extract_effect_id(str(reply.url))

    def info(self, effect: str) -> Effect:
        effect_id = self.resolve_id(effect)
        about = exec_spec(self.http, ep_discovery.build_effect_detail(effect_id))
        found = ep_discovery.parse_effect_info(about, effect_id=effect_id)
        try:
            totals = exec_spec(self.http, ep_discovery.build_effect_totals(effect_id))
        except (exceptions.InvalidResponse, exceptions.SignatureError):
            return found
        return extract_effect(about, totals)

    def videos(
        self, effect: str, *, count: int = 20, cursor: int = 0
    ) -> tuple[list[Video], int, bool]:
        effect_id = self.resolve_id(effect)
        data = exec_spec(
            self.http, ep_discovery.build_effect_videos(effect_id, count=count, cursor=cursor)
        )
        return ep_discovery.parse_effect_videos_page(data)

    def iter_videos(
        self,
        effect: str,
        *,
        amount: int = 0,
        page_size: int = 20,
        max_pages: int | None = None,
    ) -> Iterator[Video]:
        effect_id = self.resolve_id(effect)
        return paginate(
            lambda cur: self.videos(effect_id, count=page_size, cursor=cur),
            amount=amount,
            max_pages=max_pages,
            key=id_key,
        )


class AsyncEffectService:
    """Effect (filter) details and the videos that use one."""

    def __init__(self, http: AsyncHttpClient, *, get_ua: Callable[[], str | None] | None = None):
        self.http = http
        self._get_ua = get_ua

    async def resolve_id(self, effect: str) -> str:
        """The ID from an effect ID, a full link, or a short link."""
        link = str(effect).strip()
        try:
            return extract_effect_id(link)
        except ValueError:
            if not (link.startswith(("http://", "https://")) and "tiktok.com" in link.lower()):
                raise
        reply = await self.http.raw_request(
            "GET",
            link,
            headers={"User-Agent": resolve_ua(self.http, self._get_ua), "Accept": "text/html"},
            allow_redirects=True,
            timeout=config.DEFAULT_TIMEOUT,
        )
        return extract_effect_id(str(reply.url))

    async def info(self, effect: str) -> Effect:
        effect_id = await self.resolve_id(effect)
        about = await async_exec_spec(self.http, ep_discovery.build_effect_detail(effect_id))
        found = ep_discovery.parse_effect_info(about, effect_id=effect_id)
        try:
            totals = await async_exec_spec(self.http, ep_discovery.build_effect_totals(effect_id))
        except (exceptions.InvalidResponse, exceptions.SignatureError):
            return found
        return extract_effect(about, totals)

    async def videos(
        self, effect: str, *, count: int = 20, cursor: int = 0
    ) -> tuple[list[Video], int, bool]:
        effect_id = await self.resolve_id(effect)
        data = await async_exec_spec(
            self.http, ep_discovery.build_effect_videos(effect_id, count=count, cursor=cursor)
        )
        return ep_discovery.parse_effect_videos_page(data)

    async def iter_videos(
        self,
        effect: str,
        *,
        amount: int = 0,
        page_size: int = 20,
        max_pages: int | None = None,
    ) -> AsyncIterator[Video]:
        effect_id = await self.resolve_id(effect)
        async for video in async_paginate(
            lambda cur: self.videos(effect_id, count=page_size, cursor=cur),
            amount=amount,
            max_pages=max_pages,
            key=id_key,
        ):
            yield video
