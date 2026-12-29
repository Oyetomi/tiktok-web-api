"""Synchronous and asynchronous comment and reply services."""
from __future__ import annotations

import builtins
from collections.abc import AsyncIterator, Callable, Iterator
from typing import Any

from ..async_http import AsyncHttpClient
from ..endpoints import comments as ep_comments
from ..endpoints import interact as ep_interact
from ..http import HttpClient
from ..pagination import async_paginate, paginate
from ..types import Comment
from ._common import async_exec_spec, cid_key, exec_spec
from .feeds import AsyncFeedService, FeedService


class CommentService:
    """Read, paginate, publish, reply, like, and delete comments."""

    def __init__(
        self,
        http: HttpClient,
        *,
        feeds: FeedService | None = None,
        resolve_video_id: Callable[[str], str] | None = None,
    ):
        self.http = http
        self.feeds = feeds if feeds is not None else FeedService(http)
        self._resolve_video_id = resolve_video_id

    def _resolve(self, aweme_id_or_url: str) -> str:
        s = str(aweme_id_or_url).strip()
        if s.isdigit():
            return s
        if self._resolve_video_id is not None:
            return self._resolve_video_id(s)
        return self.feeds.resolve_video_id(s)

    def list(
        self, aweme_id: str, *, count: int = 20, cursor: int = 0
    ) -> tuple[builtins.list[Comment], int, bool]:
        video_id = self._resolve(aweme_id)
        data = exec_spec(self.http, ep_comments.build_comments(video_id, count=count, cursor=cursor))
        return ep_comments.parse_comments_page(data)

    def iter_list(
        self,
        aweme_id: str,
        *,
        amount: int = 0,
        page_size: int = 20,
        max_pages: int | None = None,
    ) -> Iterator[Comment]:
        video_id = self._resolve(aweme_id)
        return paginate(
            lambda cur: self.list(video_id, count=page_size, cursor=cur),
            amount=amount,
            max_pages=max_pages,
            key=cid_key,
        )

    def replies(
        self, aweme_id: str, comment_id: str, *, count: int = 20, cursor: int = 0
    ) -> tuple[builtins.list[Comment], int, bool]:
        video_id = self._resolve(aweme_id)
        data = exec_spec(
            self.http,
            ep_comments.build_comment_replies(video_id, comment_id, count=count, cursor=cursor),
        )
        return ep_comments.parse_comments_page(data)

    def iter_replies(
        self,
        aweme_id: str,
        comment_id: str,
        *,
        amount: int = 0,
        page_size: int = 20,
        max_pages: int | None = None,
    ) -> Iterator[Comment]:
        video_id = self._resolve(aweme_id)
        return paginate(
            lambda cur: self.replies(video_id, comment_id, count=page_size, cursor=cur),
            amount=amount,
            max_pages=max_pages,
            key=cid_key,
        )

    def publish(
        self,
        aweme_id: str,
        text: str,
        *,
        reply_id: str | None = None,
        check: bool = False,
    ) -> dict[str, Any]:
        video_id = self._resolve(aweme_id)
        data = exec_spec(
            self.http, ep_comments.build_comment_publish(video_id, text, reply_id=reply_id)
        )
        if check:
            ep_interact.check_action_response(data, action="comment")
        return data

    def delete(self, *, cid: str, aweme_id: str, check: bool = False) -> dict[str, Any]:
        video_id = self._resolve(aweme_id)
        data = exec_spec(self.http, ep_comments.build_comment_delete(cid=cid, video_id=video_id))
        if check:
            ep_interact.check_action_response(data, action="comment_delete")
        return data

    def like(self, *, cid: str, aweme_id: str, check: bool = False) -> dict[str, Any]:
        video_id = self._resolve(aweme_id)
        data = exec_spec(
            self.http, ep_comments.build_comment_digg(cid=cid, video_id=video_id, digg_type=1)
        )
        if check:
            ep_interact.check_action_response(data, action="comment_like")
        return data

    def unlike(self, *, cid: str, aweme_id: str, check: bool = False) -> dict[str, Any]:
        video_id = self._resolve(aweme_id)
        data = exec_spec(
            self.http, ep_comments.build_comment_digg(cid=cid, video_id=video_id, digg_type=2)
        )
        if check:
            ep_interact.check_action_response(data, action="comment_unlike")
        return data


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
        data = await async_exec_spec(
            self.http, ep_comments.build_comments(video_id, count=count, cursor=cursor)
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
            key=cid_key,
        ):
            yield c

    async def replies(
        self, aweme_id: str, comment_id: str, *, count: int = 20, cursor: int = 0
    ) -> tuple[builtins.list[Comment], int, bool]:
        video_id = await self._resolve(aweme_id)
        data = await async_exec_spec(
            self.http,
            ep_comments.build_comment_replies(video_id, comment_id, count=count, cursor=cursor),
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
            key=cid_key,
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
        data = await async_exec_spec(
            self.http, ep_comments.build_comment_publish(video_id, text, reply_id=reply_id)
        )
        if check:
            ep_interact.check_action_response(data, action="comment")
        return data

    async def delete(self, *, cid: str, aweme_id: str, check: bool = False) -> dict[str, Any]:
        video_id = await self._resolve(aweme_id)
        data = await async_exec_spec(
            self.http, ep_comments.build_comment_delete(cid=cid, video_id=video_id)
        )
        if check:
            ep_interact.check_action_response(data, action="comment_delete")
        return data

    async def like(self, *, cid: str, aweme_id: str, check: bool = False) -> dict[str, Any]:
        video_id = await self._resolve(aweme_id)
        data = await async_exec_spec(
            self.http, ep_comments.build_comment_digg(cid=cid, video_id=video_id, digg_type=1)
        )
        if check:
            ep_interact.check_action_response(data, action="comment_like")
        return data

    async def unlike(self, *, cid: str, aweme_id: str, check: bool = False) -> dict[str, Any]:
        video_id = await self._resolve(aweme_id)
        data = await async_exec_spec(
            self.http, ep_comments.build_comment_digg(cid=cid, video_id=video_id, digg_type=2)
        )
        if check:
            ep_interact.check_action_response(data, action="comment_unlike")
        return data
