"""Asynchronous `AsyncServiceRegistry` facade and backwards-compatible service exports."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from ..async_http import AsyncHttpClient
from ..settings import DeviceProfile
from .account import AsyncAccountService
from .analytics import AsyncAnalyticsService
from .comments import AsyncCommentService
from .direct import AsyncDirectService
from .effects import AsyncEffectService
from .feeds import AsyncFeedService
from .hashtags import AsyncHashtagService
from .interact import AsyncInteractService
from .live import AsyncLiveService
from .music import AsyncMusicService
from .search import AsyncSearchService
from .users import AsyncUserService

__all__ = [
    "AsyncAccountService",
    "AsyncAnalyticsService",
    "AsyncCommentService",
    "AsyncDirectService",
    "AsyncEffectService",
    "AsyncFeedService",
    "AsyncHashtagService",
    "AsyncInteractService",
    "AsyncLiveService",
    "AsyncMusicService",
    "AsyncSearchService",
    "AsyncServiceRegistry",
    "AsyncUserService",
]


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
    effects: AsyncEffectService
    direct: AsyncDirectService
    live: AsyncLiveService
    analytics: AsyncAnalyticsService
    account: AsyncAccountService

    @classmethod
    def from_http(
        cls,
        http: AsyncHttpClient,
        *,
        get_im_host: Callable[[], str] | None = None,
        get_device_id: Callable[[], str] | None = None,
        get_device: Callable[[], DeviceProfile | None] | None = None,
        get_ua: Callable[[], str | None] | None = None,
    ) -> AsyncServiceRegistry:
        music = AsyncMusicService(http, get_ua=get_ua)
        feeds = AsyncFeedService(http, music=music, get_ua=get_ua)
        users = AsyncUserService(
            http,
            get_device=get_device,
            get_ua=get_ua,
            resolve_video_id=feeds.resolve_video_id,
        )
        comments = AsyncCommentService(http, feeds=feeds)
        interact = AsyncInteractService(http, users=users, feeds=feeds)
        search = AsyncSearchService(http)
        hashtags = AsyncHashtagService(http)
        direct = AsyncDirectService(
            http,
            get_im_host=get_im_host,
            get_device_id=get_device_id,
            get_device=get_device,
            get_ua=get_ua,
        )
        live = AsyncLiveService(
            http,
            get_device_id=get_device_id,
            get_device=get_device,
            get_ua=get_ua,
        )
        return cls(
            users=users,
            feeds=feeds,
            comments=comments,
            interact=interact,
            search=search,
            hashtags=hashtags,
            music=music,
            effects=AsyncEffectService(http, get_ua=get_ua),
            direct=direct,
            live=live,
            analytics=AsyncAnalyticsService(http, resolve_video_id=feeds.resolve_video_id),
            account=AsyncAccountService(http, users=users),
        )
