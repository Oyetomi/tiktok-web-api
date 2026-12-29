"""Synchronous and asynchronous hashtag (challenge) services."""
from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from typing import Any

from ..async_http import AsyncHttpClient
from ..endpoints import discovery as ep_discovery
from ..endpoints import users as ep_users
from ..http import HttpClient
from ..pagination import async_paginate, paginate
from ..types import HashtagDetail, Video
from ._common import async_exec_spec, exec_spec, id_key


class HashtagService:
    """Hashtag (challenge) metadata and videos."""

    def __init__(self, http: HttpClient):
        self.http = http

    def detail(self, name: str) -> dict[str, Any]:
        return exec_spec(self.http, ep_discovery.build_hashtag_detail(name))

    def info(self, name: str) -> HashtagDetail:
        return ep_discovery.parse_hashtag_info(self.detail(name), name=name)

    def resolve_id(self, challenge_id_or_name: str) -> str:
        cid = challenge_id_or_name.strip().lstrip("#")
        if cid.isdigit():
            return cid
        return ep_discovery.extract_challenge_id(self.detail(cid), raw_name=challenge_id_or_name)

    def videos(
        self, challenge_id: str, *, count: int = 30, cursor: int = 0
    ) -> tuple[list[Video], int, bool]:
        cid = self.resolve_id(challenge_id)
        data = exec_spec(
            self.http, ep_discovery.build_hashtag_videos(cid, count=count, cursor=cursor)
        )
        return ep_users.parse_video_list_page(data)

    def iter_videos(
        self,
        challenge_id_or_name: str,
        *,
        amount: int = 0,
        page_size: int = 30,
        max_pages: int | None = None,
    ) -> Iterator[Video]:
        cid = self.resolve_id(challenge_id_or_name)
        return paginate(
            lambda cur: self.videos(cid, count=page_size, cursor=cur),
            amount=amount,
            max_pages=max_pages,
            key=id_key,
        )


class AsyncHashtagService:
    """Native async hashtag metadata and videos."""

    def __init__(self, http: AsyncHttpClient):
        self.http = http

    async def detail(self, name: str) -> dict[str, Any]:
        return await async_exec_spec(self.http, ep_discovery.build_hashtag_detail(name))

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
        data = await async_exec_spec(
            self.http, ep_discovery.build_hashtag_videos(cid, count=count, cursor=cursor)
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
            key=id_key,
        ):
            yield v
