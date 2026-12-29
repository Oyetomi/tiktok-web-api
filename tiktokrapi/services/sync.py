"""Synchronous `ServiceRegistry` facade and backwards-compatible service exports."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from ..http import HttpClient
from ..settings import DeviceProfile
from ..types import User, Video
from .account import AccountService
from .analytics import AnalyticsService
from .comments import CommentService
from .direct import DirectService
from .effects import EffectService
from .feeds import FeedService
from .hashtags import HashtagService
from .interact import InteractService
from .live import LiveService
from .music import MusicService
from .search import SearchService
from .users import UserService

__all__ = [
    "AccountService",
    "AnalyticsService",
    "CommentService",
    "DirectService",
    "EffectService",
    "FeedService",
    "HashtagService",
    "InteractService",
    "LiveService",
    "MusicService",
    "SearchService",
    "ServiceRegistry",
    "UserService",
]


@dataclass(frozen=True)
class ServiceRegistry:
    """Symmetric, collision-free container of all synchronous domain services (`client.services`)."""

    users: UserService
    feeds: FeedService
    comments: CommentService
    interact: InteractService
    search: SearchService
    hashtags: HashtagService
    music: MusicService
    effects: EffectService
    direct: DirectService
    live: LiveService
    analytics: AnalyticsService
    account: AccountService

    @classmethod
    def from_http(
        cls,
        http: HttpClient,
        *,
        get_im_host: Callable[[], str] | None = None,
        get_device_id: Callable[[], str] | None = None,
        get_device: Callable[[], DeviceProfile | None] | None = None,
        get_ua: Callable[[], str | None] | None = None,
        resolve_video_id: Callable[[str], str] | None = None,
        get_user_detail: Callable[..., User] | None = None,
        get_video_info: Callable[[str], Video] | None = None,
    ) -> ServiceRegistry:
        music = MusicService(http, get_ua=get_ua)
        feeds = FeedService(http, music=music, get_ua=get_ua)
        vid_resolver = resolve_video_id or feeds.resolve_video_id
        users = UserService(
            http,
            get_device=get_device,
            get_ua=get_ua,
            resolve_video_id=vid_resolver,
        )
        comments = CommentService(http, feeds=feeds, resolve_video_id=resolve_video_id)
        interact = InteractService(
            http,
            users=users,
            feeds=feeds,
            resolve_video_id=resolve_video_id,
            get_user_detail=get_user_detail,
            get_video_info=get_video_info,
        )
        search = SearchService(http)
        hashtags = HashtagService(http)
        direct = DirectService(
            http,
            get_im_host=get_im_host,
            get_device_id=get_device_id,
            get_device=get_device,
            get_ua=get_ua,
        )
        live = LiveService(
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
            effects=EffectService(http, get_ua=get_ua),
            direct=direct,
            live=live,
            analytics=AnalyticsService(http, resolve_video_id=vid_resolver),
            account=AccountService(http, users=users),
        )
