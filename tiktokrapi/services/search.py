"""Synchronous and asynchronous search services."""
from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from typing import Any

from ..async_http import AsyncHttpClient
from ..endpoints import discovery as ep_discovery
from ..http import HttpClient
from ..pagination import async_paginate, paginate
from ..types import SearchSuggestion, User, Video
from ._common import async_exec_spec, exec_spec, id_key


class SearchService:
    """Video and user search (raw, typed, and auto-paginated)."""

    def __init__(self, http: HttpClient):
        self.http = http

    def general(self, keyword: str, *, cursor: int = 0, count: int = 12) -> dict[str, Any]:
        return exec_spec(
            self.http, ep_discovery.build_search_general(keyword, cursor=cursor, count=count)
        )

    def videos(
        self, keyword: str, *, cursor: int = 0, count: int = 12
    ) -> tuple[list[Video], int, bool]:
        return ep_discovery.parse_search_videos_page(
            self.general(keyword, cursor=cursor, count=count)
        )

    def iter_videos(
        self,
        keyword: str,
        *,
        amount: int = 0,
        page_size: int = 12,
        max_pages: int | None = None,
    ) -> Iterator[Video]:
        return paginate(
            lambda cur: self.videos(keyword, cursor=cur, count=page_size),
            amount=amount,
            max_pages=max_pages,
            key=id_key,
        )

    def users_raw(self, keyword: str, *, cursor: int = 0, count: int = 12) -> dict[str, Any]:
        return exec_spec(
            self.http, ep_discovery.build_search_users(keyword, cursor=cursor, count=count)
        )

    def users(
        self, keyword: str, *, cursor: int = 0, count: int = 12
    ) -> tuple[list[User], int, bool]:
        return ep_discovery.parse_search_users_page(
            self.users_raw(keyword, cursor=cursor, count=count)
        )

    def iter_users(
        self,
        keyword: str,
        *,
        amount: int = 0,
        page_size: int = 12,
        max_pages: int | None = None,
    ) -> Iterator[User]:
        return paginate(
            lambda cur: self.users(keyword, cursor=cur, count=page_size),
            amount=amount,
            max_pages=max_pages,
            key=id_key,
        )

    def suggest(self, keyword: str) -> list[SearchSuggestion]:
        return ep_discovery.parse_search_suggest(
            exec_spec(self.http, ep_discovery.build_search_suggest(keyword))
        )


class AsyncSearchService:
    """Native async video and user search."""

    def __init__(self, http: AsyncHttpClient):
        self.http = http

    async def general(self, keyword: str, *, cursor: int = 0, count: int = 12) -> dict[str, Any]:
        return await async_exec_spec(
            self.http, ep_discovery.build_search_general(keyword, cursor=cursor, count=count)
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
            key=id_key,
        ):
            yield v

    async def users_raw(self, keyword: str, *, cursor: int = 0, count: int = 12) -> dict[str, Any]:
        return await async_exec_spec(
            self.http, ep_discovery.build_search_users(keyword, cursor=cursor, count=count)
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
            key=id_key,
        ):
            yield u

    async def suggest(self, keyword: str) -> list[SearchSuggestion]:
        return ep_discovery.parse_search_suggest(
            await async_exec_spec(self.http, ep_discovery.build_search_suggest(keyword))
        )
