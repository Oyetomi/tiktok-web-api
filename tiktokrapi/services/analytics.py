"""Synchronous and asynchronous analytics for the logged-in account and its posts."""
from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterable
from typing import Any

from .. import exceptions
from ..async_http import AsyncHttpClient
from ..endpoints import analytics as ep_analytics
from ..http import HttpClient
from ..types import AccountAnalytics, VideoAnalytics
from ..utils import extract_video_id
from ._common import async_exec_spec, exec_spec


def _own_video(data: dict[str, Any], video_id: str) -> VideoAnalytics:
    """TikTok answers for other people's posts too, just without the figures."""
    result = ep_analytics.parse_video_analytics(data)
    if not result.video.id:
        raise exceptions.NotFound(f"No analytics for {video_id}: it must be a post on your own account")
    return result


class AnalyticsService:
    """The figures TikTok Studio shows about your account and posts."""

    def __init__(self, http: HttpClient, *, resolve_video_id: Callable[[str], str] | None = None):
        self.http = http
        self._resolve_video_id = resolve_video_id or extract_video_id

    def insights(self, requests: Iterable[dict[str, Any]], *, tz_offset: int = 0) -> dict[str, Any]:
        return exec_spec(self.http, ep_analytics.build_insights(requests, tz_offset=tz_offset))

    def account(self, *, days: int = 7) -> AccountAnalytics:
        data = exec_spec(self.http, ep_analytics.build_account_analytics(days))
        return ep_analytics.parse_account_analytics(data, days=days)

    def video(self, video_id_or_url: str) -> VideoAnalytics:
        video_id = self._resolve_video_id(video_id_or_url)
        return _own_video(exec_spec(self.http, ep_analytics.build_video_analytics(video_id)), video_id)


class AsyncAnalyticsService:
    """Native async version of `AnalyticsService`."""

    def __init__(
        self, http: AsyncHttpClient, *, resolve_video_id: Callable[[str], Awaitable[str]] | None = None
    ):
        self.http = http
        self._resolve_video_id = resolve_video_id

    async def insights(self, requests: Iterable[dict[str, Any]], *, tz_offset: int = 0) -> dict[str, Any]:
        return await async_exec_spec(self.http, ep_analytics.build_insights(requests, tz_offset=tz_offset))

    async def account(self, *, days: int = 7) -> AccountAnalytics:
        data = await async_exec_spec(self.http, ep_analytics.build_account_analytics(days))
        return ep_analytics.parse_account_analytics(data, days=days)

    async def video(self, video_id_or_url: str) -> VideoAnalytics:
        if self._resolve_video_id is not None:
            video_id = await self._resolve_video_id(video_id_or_url)
        else:
            video_id = extract_video_id(video_id_or_url)
        data = await async_exec_spec(self.http, ep_analytics.build_video_analytics(video_id))
        return _own_video(data, video_id)
